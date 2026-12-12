/* Local aircraft overlays; only geographic background tiles go to OpenStreetMap. */
'use strict';
const FrwMap=(()=>{
  let map,tiles,antenna,onSelect,stationKey=null,centred=false,rows=[],flarmTracks=[],selection='',lastConfig=null,keyData=null,keyVersion=0;
  const aircraft=new Map();
  const flarm=new Map();
  const symbolPathCache=new Map();
  const el=id=>document.getElementById(id);
  const positioned=row=>Number.isFinite(row.latitude)&&Number.isFinite(row.longitude)&&Math.abs(row.latitude)<=90&&Math.abs(row.longitude)<=180;
  const symbolPaths=Object.freeze({
    light:'M16 1L17.6 5V12L30 13V15L17.6 16V26L21 27V28L16 29L11 28V27L14.4 26V16L2 15V13L14.4 12V5Z M11 5H21V6H11Z',
    small:'M16 1L18 5V12L29 15V17L18 19V26L22 27V28L16 29L10 28V27L14 26V19L3 17V15L14 12V5Z M8 11A1.3 4 0 1 1 10.6 11A1.3 4 0 1 1 8 11Z M21.4 11A1.3 4 0 1 1 24 11A1.3 4 0 1 1 21.4 11Z',
    large:'M16 1L18 5V12L30 20V22L18 19V26L22 27V28L16 29L10 28V27L14 26V19L2 22V20L14 12V5Z',
    vortex:'M16 1L18 5V11L30 20V23L18 19V26L22 27V28L16 29L10 28V27L14 26V19L2 23V20L14 11V5Z',
    heavy:'M16 1L18.5 5V12L30 20V22L18.5 19V26L22.5 27V28L16 29L9.5 28V27L13.5 26V19L2 22V20L13.5 12V5Z',
    performance:'M16 1L17.8 5V8L27 24V26L20 23L21 29L16 27L11 29L12 23L5 26V24L14.2 8V5Z',
    helicopter:'M12.5 6A3.5 7 0 1 1 19.5 6A3.5 7 0 1 1 12.5 6Z M14.6 17H17.4L17 29H15Z M11 27H21V28.5H11Z M4 7L5 5L28 21L27 23Z M27 5L28 7L5 23L4 21Z',
    glider:'M16 4L17 8V13L31 14V16L17 16V25L20 26V27L16 28L12 27V26L15 25V16L1 16V14L15 13V8Z',
    balloon:'M6 2A10 11 0 1 1 26 2A10 11 0 1 1 6 2Z M9 19H23L19 28H13Z M13 28H19V31H13Z',
    parachute:'M2 12L4 7L9 3L16 1L23 3L28 7L30 12L23 10L16 12L9 10Z M14 24A2 2 0 1 1 18 24A2 2 0 1 1 14 24Z M15 27H17L18 31H14Z',
    ultralight:'M16 3L30 24L18 20L16 24L14 20L2 24Z M15.3 18H16.7V29H15.3Z',
    uav:'M16 7L17.3 10V14L31 15V18L17.3 18V25L22 28L21 30L16 27L11 30L10 28L14.7 25V18L1 18V15L14.7 14V10Z',
    space:'M16 1L19 6V16L25 27V29L19 25H13L7 29V27L13 16V6Z',
    vehicle:'M11 5H21L22 8V27H10V8Z M9 9H11V13H9Z M21 9H23V13H21Z M9 21H11V25H9Z M21 21H23V25H21Z',
    obstacle:'M16 2L29 26H3Z',
    unknown:'M16 2L25 23L16 19L7 23Z'
  });
  const trafficColors=Object.freeze({
    arrival:{fill:'#22c55e',stroke:'#14532d',trail:'#22c55e',label:'Arrival (descending)'},
    departure:{fill:'#3b82f6',stroke:'#1e3a8a',trail:'#3b82f6',label:'Departure (climbing)'},
    ground:{fill:'#94a3b8',stroke:'#334155',trail:'#64748b',label:'On ground'},
    enroute:{fill:'#38c8ad',stroke:'#155b51',trail:'#087768',label:'En route'}
  });
  function init(select){
    onSelect=select;
    map=L.map('airspace-map',{zoomControl:true,scrollWheelZoom:false,minZoom:2,maxZoom:18,worldCopyJump:true}).setView([0,0],2);
    L.control.scale({imperial:true,metric:true}).addTo(map);
    tiles=L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{
      maxZoom:19,referrerPolicy:'strict-origin-when-cross-origin',
      attribution:'&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors'
    }).addTo(map);
    let tileFailures=0;
    tiles.on('loading',()=>{tileFailures=0;});
    tiles.on('tileerror',()=>{tileFailures++;el('map-tile-status').textContent='Map tiles unavailable. Aircraft positions still update; use the range radar below for an offline view.';el('map-tile-status').hidden=false;});
    tiles.on('load',()=>{if(!tileFailures)el('map-tile-status').hidden=true;});
    el('map-home').onclick=()=>{if(antenna)map.setView(antenna.getLatLng(),9);};
    el('map-fit').onclick=fit;
    map.on('moveend',projectLayers);
    new ResizeObserver(resize).observe(el('airspace-map'));
  }
  function visual(row,chosen){
    const actualSymbol=keyData?.symbols?.[row.symbol]?row.symbol:'unknown';
    const role=keyData?.roles?.[row.firefighting_role]||null;
    const symbol=actualSymbol==='unknown'&&role&&symbolPaths[role.symbol]?role.symbol:actualSymbol;
    let colors,colorClass;
    if(row.map_emergency===true||row.conflict==='red'){
      colors={fill:'#fff0f1',stroke:'#7a1220',trail:'#ff2d3f'};colorClass='aircraft-symbol--alert';
    }else if(row.conflict==='yellow'){
      colors={fill:'#fffde2',stroke:'#705400',trail:'#eab308'};colorClass='aircraft-symbol--conflict';
    }else if(chosen){
      colors={fill:'#ffbd45',stroke:'#694700',trail:'#c27900'};colorClass='aircraft-symbol--selected';
    }else if(role){
      colors={fill:role.fill,stroke:role.stroke,trail:role.fill};colorClass='aircraft-symbol--role-'+row.firefighting_role;
    }else{
      const flow=trafficColors[row.flow]?row.flow:'enroute';colors=trafficColors[flow];colorClass='aircraft-symbol--'+flow;
    }
    const category=keyData?.symbols?.[actualSymbol]?.label||'Unknown category';
    const description=[row.callsign||row.icao,category,role?.label,row.map_emergency===true?'Emergency reported by transponder':null,row.conflict==='red'?'Red conflict warning':row.conflict==='yellow'?'Conflict warning':null].filter(Boolean).join(' · ');
    return {symbol,role,category,colors,colorClass,description};
  }
  function addSymbol(svg,symbol,track,size,colors,className){
    const shape=document.createElementNS(svg.namespaceURI,'path');
    shape.setAttribute('d',symbolPaths[symbol]||symbolPaths.unknown);
    shape.setAttribute('fill',colors.fill);shape.setAttribute('stroke',colors.stroke);
    shape.setAttribute('stroke-width','1.4');shape.setAttribute('stroke-linejoin','round');
    svg.setAttribute('viewBox','0 0 32 32');svg.setAttribute('aria-hidden','true');
    svg.setAttribute('class',className);
    const group=document.createElementNS(svg.namespaceURI,'g');
    const nonDirectional=['balloon','parachute','obstacle'].includes(symbol);
    const heading=Number.isFinite(track)?((track%360)+360)%360:0;
    group.setAttribute('transform','rotate('+String(nonDirectional?0:heading)+' 16 16)');
    group.append(shape);svg.append(group);
    svg.setAttribute('width',String(size||28));svg.setAttribute('height',String(size||28));
  }
  function icon(row,chosen){
    const state=visual(row,chosen);
    const content=document.createElement('div');content.className='aircraft-marker-content';
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    const info=keyData?.symbols?.[state.symbol]||keyData?.symbols?.unknown;
    if(keyData)addSymbol(svg,state.symbol,row.track,info?.size||28,state.colors,'aircraft-symbol '+state.colorClass);
    else{
      const shape=document.createElementNS(svg.namespaceURI,'path');
      shape.setAttribute('d','M18 2 21 14 32 22 32 25 21 22 20 29 24 32 24 34 18 32 12 34 12 32 16 29 15 22 4 25 4 22 15 14Z');
      shape.setAttribute('fill','#62e0b6');shape.setAttribute('stroke','#3a806f');
      svg.setAttribute('viewBox','0 0 36 36');svg.setAttribute('aria-hidden','true');
      svg.setAttribute('width','36');svg.setAttribute('height','36');
      shape.setAttribute('transform','rotate('+String(Number.isFinite(row.track)?row.track:0)+' 18 18)');svg.append(shape);
    }
    content.append(svg);
    const label=document.createElement('span');label.className='aircraft-map-label';label.textContent=(row.callsign||row.icao).trim();content.append(label);
    if(state.role){const tag=document.createElement('span');tag.className='aircraft-role-tag';tag.textContent=state.role.tag;content.append(tag);}
    const iconSize=Math.max(36,(info?.size||28)+8);
    return L.divIcon({html:content,className:'aircraft-map-icon'+(chosen?' is-selected':''),iconSize:[iconSize,iconSize],iconAnchor:[iconSize/2,iconSize/2],popupAnchor:[0,-iconSize/2]});
  }
  function tooltipText(description){
    const label=document.createElement('span');label.textContent=description;return label;
  }
  function flarmIcon(track,chosen){
    const content=document.createElement('div');content.className='aircraft-marker-content flarm-marker-content';
    const dot=document.createElement('span');dot.className='flarm-marker';dot.setAttribute('aria-hidden','true');content.append(dot);
    const label=document.createElement('span');label.className='aircraft-map-label';label.textContent='FLARM · '+String(track.callsign||track.registration||('Track '+String(track.id||'').slice(0,8))).slice(0,28);content.append(label);
    return L.divIcon({html:content,className:'aircraft-map-icon flarm-map-icon'+(chosen?' is-selected':''),iconSize:[36,36],iconAnchor:[18,18]});
  }
  function update(next,config,selected,tracks=[]){
    if(!map)return;
    lastConfig=config;rows=next.filter(positioned);selection=selected;
    const now=Date.now()/1000;
    flarmTracks=(Array.isArray(tracks)?tracks:[]).filter(row=>row&&positioned(row)&&Number.isFinite(row.expires_at)&&row.expires_at>now);
    const station=config&&Number.isFinite(config.latitude)&&Number.isFinite(config.longitude)?[config.latitude,config.longitude]:null;
    const key=station?station.join(','):'';
    if(key!==stationKey){
      if(antenna){antenna.remove();antenna=null;}
      if(station){
        antenna=L.circleMarker(station,{radius:6,color:'#ffffff',weight:2,fillColor:'#087768',fillOpacity:1}).addTo(map).bindTooltip('Your antenna');
        map.setView(station,9);centred=true;
      }
      stationKey=key;
    }
    if(!centred&&(rows.length||flarmTracks.length)){const first=rows[0]||flarmTracks[0];map.setView([first.latitude,first.longitude],9);centred=true;}
    el('map-home').disabled=!antenna;el('map-fit').disabled=!(rows.length||flarmTracks.length);
    el('map-summary').textContent=`${rows.length} ADS-B aircraft with a position${next.length>rows.length?` · ${next.length-rows.length} awaiting coordinates`:''}${flarmTracks.length?` · ${flarmTracks.length} nearby FLARM tracks`:''}`;
    el('map-empty').hidden=rows.length>0||flarmTracks.length>0;
    const present=new Set(rows.map(row=>row.icao));
    for(const [icao,entry] of aircraft){if(!present.has(icao)){entry.marker.remove();entry.trail.remove();aircraft.delete(icao);}}
    for(const row of rows){
      const chosen=row.icao===selection;
      let entry=aircraft.get(row.icao);
      if(!entry){
        const state=visual(row,chosen);
        const marker=L.marker([row.latitude,row.longitude],{icon:icon(row,chosen),keyboard:true,title:state.description,alt:state.description,riseOnHover:true}).addTo(map);
        marker.bindTooltip(tooltipText(state.description),{direction:'top',offset:[0,-12]});
        marker.on('click',()=>{onSelect(row.icao);focus(row.icao);});
        const trail=L.polyline([],{color:'#087768',weight:2,opacity:.65,interactive:false}).addTo(map);
        entry={marker,trail,iconKey:''};aircraft.set(row.icao,entry);
      }
      const state=visual(row,chosen);
      const iconKey=[keyVersion,row.callsign,row.track,row.symbol,row.firefighting_role,row.flow,row.map_emergency,row.conflict,chosen,state.colors.fill,state.colors.stroke].join('|');
      if(iconKey!==entry.iconKey){entry.marker.setIcon(icon(row,chosen));entry.iconKey=iconKey;entry.marker.options.title=state.description;entry.marker.options.alt=state.description;entry.marker.setTooltipContent(tooltipText(state.description));}
      entry.marker.setZIndexOffset(chosen?1000:0);
      entry.trail.setStyle({color:state.colors.trail,weight:chosen?3:2,opacity:chosen?.95:.55});
      if(chosen)entry.trail.bringToFront();
    }
    const presentFlarm=new Set(flarmTracks.map(row=>'FLARM:'+String(row.id||'')));
    for(const [id,entry] of flarm){if(!presentFlarm.has(id)){entry.marker.remove();flarm.delete(id);}}
    for(const track of flarmTracks){
      const id='FLARM:'+String(track.id||''),chosen=id===selection;
      let entry=flarm.get(id);
      if(!entry){const marker=L.marker([track.latitude,track.longitude],{icon:flarmIcon(track,chosen),keyboard:true,title:'Select nearby FLARM track',alt:'FLARM nearby traffic',riseOnHover:true}).addTo(map);marker.on('click',()=>{onSelect(id);focus(id);});entry={marker,iconKey:''};flarm.set(id,entry);}
      const iconKey=[track.callsign,track.registration,chosen].join('|');
      if(iconKey!==entry.iconKey){entry.marker.setIcon(flarmIcon(track,chosen));entry.iconKey=iconKey;}
      entry.marker.setLatLng([track.latitude,track.longitude]);entry.marker.setZIndexOffset(chosen?1100:100);
    }
    projectLayers();
  }
  function projectLayers(){
    if(!map)return;
    const centre=map.getCenter().lng;
    const nearby=(longitude,reference)=>longitude+360*Math.round((reference-longitude)/360);
    for(const row of rows){
      const entry=aircraft.get(row.icao);if(!entry)continue;
      const longitude=nearby(row.longitude,centre);
      entry.marker.setLatLng([row.latitude,longitude]);
      const trail=(row.trail||[]).filter(point=>Number.isFinite(point[0])&&Number.isFinite(point[1])).map(point=>[point[0],point[1]]);
      if(trail.length)trail.push([row.latitude,row.longitude]);
      // Work backwards from the current marker to keep tracks continuous at the date line.
      let reference=longitude;
      for(let i=trail.length-1;i>=0;i--){trail[i][1]=nearby(trail[i][1],reference);reference=trail[i][1];}
      entry.trail.setLatLngs(trail);
    }
    if(antenna&&stationKey){const [latitude,longitude]=stationKey.split(',').map(Number);antenna.setLatLng([latitude,nearby(longitude,centre)]);}
  }
  function focus(icao){
    const entry=aircraft.get(icao)||flarm.get(icao);if(!entry)return;
    requestAnimationFrame(()=>{map.invalidateSize({pan:true,animate:false});map.panTo(entry.marker.getLatLng());});
  }
  function fit(){
    const pointsRows=[...rows,...flarmTracks];if(!pointsRows.length)return;
    const longitudes=pointsRows.map(row=>(row.longitude+360)%360).sort((a,b)=>a-b);
    let gap=-1,start=longitudes[0];
    for(let i=0;i<longitudes.length;i++){const next=longitudes[(i+1)%longitudes.length]+(i===longitudes.length-1?360:0);if(next-longitudes[i]>gap){gap=next-longitudes[i];start=next%360;}}
    const points=pointsRows.map(row=>{let longitude=(row.longitude+360)%360;if(longitude<start)longitude+=360;return [row.latitude,longitude];});
    map.closePopup();map.fitBounds(points,{padding:[55,55],maxZoom:pointsRows.length===1?9:11});
  }
  function resize(){if(map&&el('airspace-map').offsetWidth&&el('airspace-map').offsetHeight)requestAnimationFrame(()=>map.invalidateSize({pan:true,animate:false,debounceMoveend:true}));}
  function renderLegend(){
    const symbols=el('aircraft-key-symbols'),roles=el('aircraft-key-roles'),status=el('aircraft-key-status');
    if(!symbols||!roles||!status)return;
    symbols.replaceChildren();roles.replaceChildren();
    if(!keyData){status.hidden=false;status.textContent='Aircraft key is temporarily unavailable. Positions remain available with the standard aircraft marker.';return;}
    status.hidden=true;
    for(const [id,info] of Object.entries(keyData.symbols||{})){
      const item=document.createElement('li'),svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
      addSymbol(svg,symbolPaths[id]?id:'unknown',0,info.size,trafficColors.enroute,'aircraft-key-symbol');
      const label=document.createElement('span');label.textContent=info.label;item.append(svg,label);symbols.append(item);
    }
    for(const role of Object.values(keyData.roles||{})){
      const item=document.createElement('li'),svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
      addSymbol(svg,symbolPaths[role.symbol]?role.symbol:'unknown',0,keyData.symbols?.[role.symbol]?.size||28,{fill:role.fill,stroke:role.stroke},'aircraft-key-symbol');
      const text=document.createElement('span'),tag=document.createElement('b'),label=document.createElement('span');
      tag.className='aircraft-role-tag';tag.textContent=role.tag;label.textContent=role.label+' · '+role.description;
      text.append(tag,label);item.append(svg,text);roles.append(item);
    }
  }
  function setKey(next){
    const valid=next&&typeof next==='object'&&next.symbols&&next.roles&&next.symbols.unknown&&
      Object.values(next.symbols).every(item=>typeof item.label==='string'&&Number.isFinite(item.size))&&
      Object.values(next.roles).every(item=>typeof item.label==='string'&&typeof item.tag==='string'&&typeof item.description==='string'&&/^#[0-9a-f]{6}$/i.test(item.fill)&&/^#[0-9a-f]{6}$/i.test(item.stroke));
    keyData=valid?next:null;keyVersion++;renderLegend();
    if(map&&lastConfig)update(rows,lastConfig,selection,flarmTracks);
  }
  function getVisual(row,chosen){return visual(row,chosen);}
  function drawRadarSymbol(ctx,row,x,y,chosen){
    if(!keyData||typeof Path2D!=='function')return false;
    const state=visual(row,chosen),pathData=symbolPaths[state.symbol];
    if(!pathData)return false;
    let shape=symbolPathCache.get(state.symbol);
    if(!shape){
      try{shape=new Path2D(pathData);}
      catch{return false;}
      symbolPathCache.set(state.symbol,shape);
    }
    const size=keyData.symbols?.[state.symbol]?.size||28,scale=size*.45/32;
    ctx.save();ctx.translate(x,y);
    if(!['balloon','parachute','obstacle'].includes(state.symbol)&&Number.isFinite(row.track))ctx.rotate(row.track*Math.PI/180);
    ctx.scale(scale,scale);ctx.translate(-16,-16);
    ctx.fillStyle=state.colors.fill;ctx.strokeStyle=state.colors.stroke;ctx.lineWidth=1.4/scale;
    ctx.fill(shape);ctx.stroke(shape);ctx.restore();
    return true;
  }
  return {init,update,focus,resize,setKey,getVisual,drawRadarSymbol};
})();
