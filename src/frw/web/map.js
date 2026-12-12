/* Local aircraft overlays; only geographic background tiles go to OpenStreetMap. */
'use strict';
const FrwMap=(()=>{
  let map,tiles,antenna,onSelect,stationKey=null,centred=false,rows=[],flarmTracks=[],selection='',lastConfig=null,keyData=null,keyVersion=0;
  const aircraft=new Map();
  const flarm=new Map();
  const marine=new Map();
  let traffic='air',vessels=[],lastFlarm=[],selectedVessel='',selectVessel=null,credited=false;
  const rangeRings=[];
  const viewKey='frw-airspace-view';
  const seaKey='omniradar-sea-view';
  let viewMode='atc',airView='atc',trafficInitialised=false,scope=null,scopeKey='';
  let flatRadar=true,lastRows=null,unavailable=false;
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
    const tileStatus=el('map-tile-status');
    tileStatus.textContent='Map tiles unavailable. Received positions still update.';
    let tileFailures=0;
    function showTileError(visible){
      if(tileStatus.hidden!==visible)return;
      tileStatus.hidden=!visible;
      if(flatRadar)requestAnimationFrame(projectLayers);
    }
    tiles.on('loading',()=>{tileFailures=0;});
    tiles.on('tileerror',()=>{tileFailures++;showTileError(true);});
    tiles.on('load',()=>{if(!tileFailures)showTileError(false);});
    el('map-home').onclick=()=>{if(antenna)map.setView(antenna.getLatLng(),9);};
    el('map-fit').onclick=fit;
    el('view-map').onclick=()=>setViewMode('map3d');
    el('view-atc').onclick=()=>setViewMode('atc');
    el('view-marine').onclick=()=>setViewMode('marine');
    let savedView='atc';
    try{savedView=localStorage.getItem(viewKey);}catch{}
    setViewMode(savedView,false);
    map.on('move',anchorScope);
    map.on('resize',drawScope);
    map.on('moveend',projectLayers);
    new ResizeObserver(resize).observe(el('airspace-map'));
  }
  function applyView(mode,save){
    viewMode=['marine','map3d'].includes(mode)?mode:'atc';
    flatRadar=viewMode!=='map3d';
    if(traffic!=='sea')airView=viewMode;
    el('airspace-map').setAttribute('data-view',viewMode);
    el('view-map').setAttribute('aria-pressed',String(!flatRadar));
    el('view-atc').setAttribute('aria-pressed',String(viewMode==='atc'));
    el('view-marine').setAttribute('aria-pressed',String(viewMode==='marine'));
    el('map-view-note').textContent=viewMode==='marine'?
      'North up · Approximate NM from map centre. Triangles show heading or course; short lines show course. AIS, not radar echoes. Not for navigation.':
      flatRadar?'ATC style · For monitoring only, not navigation or traffic control':'Map 3D · Lines connect aircraft to their positions. Height is illustrative, not terrain clearance.';
    if(save){try{localStorage.setItem(traffic==='sea'?seaKey:viewKey,viewMode);}catch{}}
    if(viewMode!=='marine'&&scope){scope.remove();scope=null;scopeKey='';}
    map.invalidateSize({pan:true,animate:false});
    drawScope();
  }
  function setViewMode(mode,save=true){
    applyView(mode,save);
    if(lastRows)update(lastRows,lastConfig,selection,lastFlarm,unavailable);
  }
  function anchorScope(){
    if(scope)L.DomUtil.setPosition(scope,map.containerPointToLayerPoint([0,0]));
  }
  function drawScope(){
    if(viewMode!=='marine')return;
    const {x:width,y:height}=map.getSize();
    if(!width||!height)return;
    const limit=Math.max(1,Math.min(width/2-44,height/2-78));
    const count=limit>=170?4:3;
    const latitude=Math.min(85.05112878,Math.abs(map.getCenter().lat));
    const nmPerPixel=40075016.686*Math.cos(latitude*Math.PI/180)/(1852*256*2**map.getZoom());
    const target=limit*nmPerPixel/count,decade=10**Math.floor(Math.log10(target));
    const step=[8,6,5,4,3,2.5,2,1.5,1.25,1].find(value=>value<=target/decade)*decade;
    const pitch=step/nmPerPixel,radius=pitch*count;
    const key=[width,height,step,radius.toFixed(2)].join(':');
    if(key===scopeKey)return;
    const add=(parent,tag,attributes)=>{
      const item=document.createElementNS('http://www.w3.org/2000/svg',tag);
      for(const [name,value] of Object.entries(attributes))item.setAttribute(name,String(value));
      parent.append(item);
      return item;
    };
    if(!scope){
      scope=add(map.getPane('overlayPane'),'svg',{class:'marine-scope leaflet-zoom-hide','aria-hidden':true,focusable:false});
      anchorScope();
    }
    scopeKey=key;
    scope.setAttribute('width',String(width));scope.setAttribute('height',String(height));
    scope.replaceChildren();
    const dial=add(scope,'g',{transform:`translate(${width/2} ${height/2})`});
    const polar=(bearing,distance)=>[Math.sin(bearing*Math.PI/180)*distance,-Math.cos(bearing*Math.PI/180)*distance];
    const label=(bearing,distance,text,kind)=>{
      const [left,top]=polar(bearing,distance);
      add(dial,'text',{x:left,y:top,class:kind}).textContent=text;
    };
    add(dial,'circle',{r:radius,class:'rim'});
    for(let bearing=0;bearing<360;bearing+=5){
      const major=bearing%30===0;
      const [outerX,outerY]=polar(bearing,radius);
      const [innerX,innerY]=polar(bearing,radius-(major?9:bearing%10===0?5:3));
      if(major){
        const [startX,startY]=polar(bearing,10);
        add(dial,'line',{x1:startX,y1:startY,x2:innerX,y2:innerY,class:'spoke'});
        if(radius>=120||bearing%90===0)label(bearing,radius+14,['N','E','S','W'][bearing/90]||String(bearing).padStart(3,'0'),'bearing');
      }
      add(dial,'line',{x1:innerX,y1:innerY,x2:outerX,y2:outerY,class:major?'major':'minor'});
    }
    for(let index=1;index<=count;index++){
      if(index<count)add(dial,'circle',{r:pitch*index,class:'ring'});
      if(index===count||(pitch>=42&&index>1))label(45,pitch*index,`${Number((step*index).toPrecision(6))} NM`,'range-label');
    }
    add(dial,'path',{d:'M0 -10V-3 M0 3V10 M-10 0H-3 M3 0H10',class:'major'});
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
  function radarIcon(row,chosen,state){
    const caution=row.map_emergency!==true&&row.conflict==='yellow';
    const warning=row.map_emergency===true?'EMERGENCY':row.conflict==='red'?'Est. conflict · red':caution?'Est. conflict · yellow':'';
    const content=document.createElement('div');
    content.className='atc-track'+(warning?(caution?' atc-caution':' atc-alert'):'');
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','-18 -18 36 36');
    svg.setAttribute('aria-hidden','true');
    if(Number.isFinite(row.track)){
      const tick=document.createElementNS(svg.namespaceURI,'line');
      tick.setAttribute('y1','-8');tick.setAttribute('y2','-25');
      tick.setAttribute('transform','rotate('+String(row.track%360)+')');
      svg.append(tick);
    }
    const target=document.createElementNS(svg.namespaceURI,'rect');
    target.setAttribute('x','-5');target.setAttribute('y','-5');
    target.setAttribute('width','10');target.setAttribute('height','10');
    svg.append(target);
    const label=document.createElement('span');label.className='atc-label';
    const identity=String(row.callsign||'').trim()||row.icao;
    const source=row.source==='radarcape-http'?' · Radarcape':row.source==='fr24-api'||row.fr24_position?' · FR24':'';
    label.textContent=String(identity).slice(0,32)+source;
    const data=[];
    if(row.on_ground===true)data.push('GND');
    else if(Number.isFinite(row.altitude))data.push(Math.round(row.altitude)+' ft');
    if(Number.isFinite(row.groundspeed))data.push(Math.round(row.groundspeed)+' kt');
    for(const text of [data.join('  '),state.role?.tag,warning]){
      if(text){const line=document.createElement('span');line.textContent=text;label.append(line);}
    }
    content.append(svg,label);
    return L.divIcon({html:content,className:'aircraft-map-icon atc-return'+(chosen?' is-selected':''),iconSize:[36,36],iconAnchor:[18,18]});
  }
  function raiseTrack(content,row){
    if(flatRadar||row.on_ground||!Number.isFinite(row.altitude)||row.altitude<=0)return;
    const rise=Math.min(108,row.altitude/400);
    content.style.top=`-${rise/0.8}px`;
    const stem=document.createElement('span');
    stem.className='altitude-stem';stem.setAttribute('aria-hidden','true');
    stem.style.height=`${rise}px`;content.append(stem);
  }
  function icon(row,chosen){
    const state=visual(row,chosen);
    if(flatRadar)return radarIcon(row,chosen,state);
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
    raiseTrack(content,row);
    return L.divIcon({html:content,className:'aircraft-map-icon'+(chosen?' is-selected':''),iconSize:[iconSize,iconSize],iconAnchor:[iconSize/2,iconSize/2],popupAnchor:[0,-iconSize/2]});
  }
  function tooltipText(description){
    const label=document.createElement('span');label.textContent=description;return label;
  }
  function bindSelection(marker,select){
    marker.on('click',select);
    marker.on('keydown',event=>{
      const key=event.originalEvent;
      if(!key||key.repeat||key.ctrlKey||key.altKey||key.metaKey||!['Enter',' '].includes(key.key))return;
      key.preventDefault();
      key.stopPropagation();
      select();
    });
  }
  function flarmIcon(track,chosen){
    const content=document.createElement('div');content.className='aircraft-marker-content flarm-marker-content';
    raiseTrack(content,track);
    const dot=document.createElement('span');dot.className='flarm-marker';dot.setAttribute('aria-hidden','true');content.append(dot);
    const label=document.createElement('span');label.className='aircraft-map-label';label.textContent='FLARM · '+String(track.callsign||track.registration||('Track '+String(track.id||'').slice(0,8))).slice(0,28);content.append(label);
    return L.divIcon({html:content,className:'aircraft-map-icon flarm-map-icon'+(chosen?' is-selected':''),iconSize:[36,36],iconAnchor:[18,18]});
  }
  function plotShips(){
    const visible=new Set(vessels.map(row=>row.mmsi));
    if(!visible.has(selectedVessel))selectedVessel='';
    for(const [identity,entry] of marine){
      if(!visible.has(identity)){entry.marker.remove();marine.delete(identity);}
    }
    const remote=vessels.some(row=>row.data_source==='AISHub');
    const credit='<a href="https://www.aishub.net/" target="_blank" rel="noopener noreferrer">Data: AISHub contributors</a>';
    if(remote!==credited){
      if(remote)map.attributionControl?.addAttribution(credit);
      else map.attributionControl?.removeAttribution(credit);
      credited=remote;
    }
    for(const row of vessels){
      const identity=row.mmsi,chosen=selectedVessel===identity;
      const title=[row.emergency,row.name||row.callsign||row.target,identity,row.data_source].filter(Boolean).join(' · ');
      const validAngle=value=>Number.isFinite(value)&&value>=0&&value<360;
      const course=validAngle(row.course_over_ground_deg)?row.course_over_ground_deg:null;
      const bearing=validAngle(row.heading_deg)?row.heading_deg:course;
      const speed=row.speed_over_ground_knots;
      const scopeMode=viewMode==='marine';
      const key=[title,bearing,course,chosen,scopeMode,speed].join('|');
      let entry=marine.get(identity);
      if(entry?.key===key)continue;
      const content=document.createElement('div');
      content.className='marine-marker'+(row.emergency?' beacon':row.data_source==='AISHub'?' partner':'')+(chosen?' chosen':'');
      const symbol=document.createElement('span');
      if(Number.isFinite(bearing)){
        symbol.className='bow';symbol.style.transform=`rotate(${bearing}deg)`;
      }
      content.append(symbol);
      if(scopeMode&&course!==null){
        const courseLine=document.createElement('i');
        courseLine.className='marine-course';courseLine.style.transform=`rotate(${course}deg)`;
        content.append(courseLine);
      }
      if(row.emergency||chosen){
        const label=document.createElement('strong');
        label.textContent=scopeMode?[row.emergency||row.data_source,row.name||row.callsign||identity,
          Number.isFinite(speed)?`${speed.toFixed(1)} kt`:''].filter(Boolean).join(' · '):title;
        content.append(label);
      }
      const icon=L.divIcon({html:content,className:'marine-icon',iconSize:[44,44],iconAnchor:[22,22]});
      if(!entry){
        const marker=L.marker([row.latitude,row.longitude],{icon,keyboard:true,title,alt:title,riseOnHover:true}).addTo(map);
        bindSelection(marker,()=>{selectedVessel=identity;plotShips();selectVessel?.(identity);});
        marker.bindTooltip(tooltipText(title));
        entry={marker};marine.set(identity,entry);
      }else{
        entry.marker.options.title=title;entry.marker.setIcon(icon);
        entry.marker.setTooltipContent(tooltipText(title));
      }
      entry.marker.getElement?.()?.setAttribute('aria-label',title);
      entry.marker.setZIndexOffset(row.emergency?1300:chosen?1200:50);
      entry.key=key;
    }
  }
  function setShipping(mode,tracks,onVessel){
    const wasSea=traffic==='sea';
    traffic=['both','sea'].includes(mode)?mode:'air';
    const sea=traffic==='sea';
    el('aircraft-map-key').hidden=sea;
    if(map&&wasSea!==sea){
      let preferred=sea?'marine':airView;
      if(sea&&!trafficInitialised){try{preferred=localStorage.getItem(seaKey)||'marine';}catch{}}
      applyView(preferred,trafficInitialised);
    }
    trafficInitialised=true;
    selectVessel=onVessel;
    vessels=traffic==='air'?[]:tracks.filter(row=>row.position_current&&positioned(row));
    if(map)update(lastRows||[],lastConfig,selection,lastFlarm,unavailable);
  }
  function focusShip(identity){
    const row=vessels.find(item=>item.mmsi===identity);
    if(!row)return;
    selectedVessel=identity;plotShips();
    map.invalidateSize({pan:true,animate:false});
    map.panTo([row.latitude,row.longitude],{animate:false});
  }
  function bounds(){
    const area=map.getBounds();
    return [area.getNorth(),area.getSouth(),area.getWest(),area.getEast()].map(value=>value.toFixed(5)).join(',');
  }
  function update(next,config,selected,tracks=[],missing=false){
    if(!map)return;
    unavailable=missing;
    lastConfig=config;lastRows=next;lastFlarm=tracks;selection=selected;
    rows=traffic==='sea'?[]:next.filter(positioned);
    const now=Date.now()/1000;
    flarmTracks=(traffic!=='sea'&&Array.isArray(tracks)?tracks:[]).filter(row=>row&&positioned(row)&&Number.isFinite(row.expires_at)&&row.expires_at>now);
    const station=config&&Number.isFinite(config.latitude)&&Number.isFinite(config.longitude)?[config.latitude,config.longitude]:null;
    const key=station?station.join(','):'';
    if(rangeRings.length&&(viewMode!=='atc'||key!==stationKey)){
      for(const ring of rangeRings.splice(0))ring.remove();
    }
    if(viewMode==='atc'&&station&&!rangeRings.length){
      for(let distance=50;distance<=300;distance+=50){
        rangeRings.push(L.circle(station,{radius:distance*1852,color:'#62b9bf',opacity:.55,weight:1,
          dashArray:'2 5',fill:false,interactive:false}).addTo(map));
      }
    }
    if(key!==stationKey){
      if(antenna){antenna.remove();antenna=null;}
      if(station){
        antenna=L.circleMarker(station,{radius:6,color:'#ffffff',weight:2,fillColor:'#087768',fillOpacity:1}).addTo(map).bindTooltip('Your antenna');
        map.setView(station,9);centred=true;
      }
      stationKey=key;
    }
    if(!centred&&(rows.length||flarmTracks.length||vessels.length)){const first=rows[0]||flarmTracks[0]||vessels[0];map.setView([first.latitude,first.longitude],9);centred=true;}
    el('map-home').disabled=!antenna;el('map-fit').disabled=!(rows.length||flarmTracks.length||vessels.length);
    el('map-summary').textContent=`${rows.length} ADS-B aircraft with a position${next.length>rows.length?` · ${next.length-rows.length} awaiting coordinates`:''}${flarmTracks.length?` · ${flarmTracks.length} nearby FLARM tracks`:''}`;
    if(unavailable)el('map-summary').textContent='Receiver unavailable · waiting for an update';
    if(traffic!=='air')el('map-summary').textContent=(traffic==='sea'?'':el('map-summary').textContent+' · ')+`${vessels.length} AIS positions`;
    if(viewMode==='marine')el('map-summary').textContent='N UP · Map centre · '+el('map-summary').textContent;
    el('map-empty').hidden=Boolean(rows.length||flarmTracks.length||vessels.length||unavailable||traffic!=='air');
    plotShips();
    const present=new Set(rows.map(row=>row.icao));
    for(const [icao,entry] of aircraft){if(!present.has(icao)){entry.marker.remove();entry.trail.remove();aircraft.delete(icao);}}
    for(const row of rows){
      const chosen=row.icao===selection;
      let entry=aircraft.get(row.icao);
      if(!entry){
        const state=visual(row,chosen);
        const marker=L.marker([row.latitude,row.longitude],{icon:icon(row,chosen),keyboard:true,title:state.description,alt:state.description,riseOnHover:true}).addTo(map);
        marker.bindTooltip(tooltipText(state.description),{direction:'top',offset:[0,-12]});
        bindSelection(marker,()=>{onSelect(row.icao);focus(row.icao);});
        const trail=L.polyline([],{color:'#087768',weight:2,opacity:.65,interactive:false}).addTo(map);
        entry={marker,trail,iconKey:''};aircraft.set(row.icao,entry);
      }
      const state=visual(row,chosen);
      const iconKey=[keyVersion,row.callsign,row.track,row.symbol,row.firefighting_role,row.flow,row.map_emergency,row.conflict,chosen,state.colors.fill,state.colors.stroke,
        flatRadar,row.altitude,row.on_ground,...(flatRadar?[row.groundspeed,row.source,row.fr24_position]:[])].join('|');
      if(iconKey!==entry.iconKey){
        entry.marker.setIcon(icon(row,chosen));entry.iconKey=iconKey;
        entry.marker.options.title=state.description;entry.marker.options.alt=state.description;
        entry.marker.setTooltipContent(tooltipText(state.description));
        const element=entry.marker.getElement?.();
        if(element){
          element.title=state.description;
          const label=element.querySelector?.('.atc-label,.aircraft-marker-content');
          if(label?.textContent && element.removeAttribute){
            element.removeAttribute('aria-label');
            element.setAttribute('aria-description',state.description);
          }else element.setAttribute('aria-label',state.description);
        }
      }
      entry.marker.setZIndexOffset(chosen?1000:flatRadar&&(row.map_emergency||row.conflict)?500:0);
      const radarTrail=flatRadar&&!row.map_emergency&&!row.conflict;
      entry.trail.setStyle({color:radarTrail?(chosen?'#66e8ff':'#e4b958'):state.colors.trail,
        weight:chosen?3:2,opacity:chosen?.95:flatRadar?.8:.55,dashArray:flatRadar?'1 6':null});
      if(chosen)entry.trail.bringToFront();
    }
    const presentFlarm=new Set(flarmTracks.map(row=>'FLARM:'+String(row.id||'')));
    for(const [id,entry] of flarm){if(!presentFlarm.has(id)){entry.marker.remove();flarm.delete(id);}}
    for(const track of flarmTracks){
      const id='FLARM:'+String(track.id||''),chosen=id===selection;
      let entry=flarm.get(id);
      if(!entry){
        const marker=L.marker([track.latitude,track.longitude],{icon:flarmIcon(track,chosen),keyboard:true,title:'Select nearby FLARM track',alt:'FLARM nearby traffic',riseOnHover:true}).addTo(map);
        bindSelection(marker,()=>{onSelect(id);focus(id);});
        entry={marker,iconKey:''};flarm.set(id,entry);
      }
      const iconKey=[track.callsign,track.registration,chosen,flatRadar,track.altitude,track.on_ground].join('|');
      if(iconKey!==entry.iconKey){entry.marker.setIcon(flarmIcon(track,chosen));entry.iconKey=iconKey;}
      entry.marker.setLatLng([track.latitude,track.longitude]);entry.marker.setZIndexOffset(chosen?1100:100);
    }
    projectLayers();
  }
  class CollisionIndex {
    constructor() {
      this.cells = new Map();
      this.width = this.height = 0;
    }
    add(box) {
      const [left,top,right,bottom]=box;
      this.width=Math.max(this.width,right-left);
      this.height=Math.max(this.height,bottom-top);
      const key=`${Math.floor(left/96)}:${Math.floor(top/64)}`;
      if(!this.cells.has(key))this.cells.set(key,[]);
      this.cells.get(key).push(box);
    }
    overlap(left,top,right,bottom,limit) {
      let area=0;
      for(let column=Math.floor((left-this.width)/96);column<=Math.floor(right/96);column++){
        for(let row=Math.floor((top-this.height)/64);row<=Math.floor(bottom/64);row++){
          const nearby=this.cells.get(`${column}:${row}`);
          if(!nearby)continue;
          for(const [west,north,east,south] of nearby){
            if(left>=east||right<=west||top>=south||bottom<=north)continue;
            area+=(Math.min(right,east)-Math.max(left,west))*(Math.min(bottom,south)-Math.max(top,north));
            if(area>=limit)return area;
          }
        }
      }
      return area;
    }
  }
  function placeRadarLabels(tracks){
    const container=el('airspace-map'),frame=container.getBoundingClientRect();
    const occupied=new CollisionIndex();
    for(const control of container.parentElement.querySelectorAll('.airspace-view,.leaflet-control,.aircraft-map-key summary,.map-status:not([hidden])')){
      const box=control.getBoundingClientRect();
      occupied.add([box.left-frame.left,box.top-frame.top,box.right-frame.left,box.bottom-frame.top]);
    }
    for(const track of tracks){
      const {x,y}=track.point;
      track.outside=x<0||y<0||x>frame.width||y>frame.height;
      if(track.outside)continue;
      const label=track.element.querySelector('.atc-label');
      if(!label){track.outside=true;continue;}
      track.width=label.offsetWidth;track.height=label.offsetHeight;
      occupied.add([x-12,y-12,x+12,y+12]);
    }
    for(const {element,point,width,height,outside} of tracks.sort((first,second)=>second.priority-first.priority)){
      element.classList.toggle('atc-outside',outside);
      if(outside)continue;
      const {x,y}=point;
      const offsets=[[28,-height-18],[-width-28,-height-18],[28,18],[-width-28,18],
        [28,-height/2],[-width-28,-height/2],[-width/2,-height-28],[-width/2,28]];
      let best,least=Infinity;
      for(const [dx,dy] of offsets){
        const left=Math.max(4,Math.min(x+dx,frame.width-width-4));
        const top=Math.max(4,Math.min(y+dy,frame.height-height-4));
        const overlap=occupied.overlap(left,top,left+width,top+height,least);
        if(overlap<least){least=overlap;best=[left,top,left+width,top+height];}
        if(!overlap)break;
      }
      occupied.add(best);
      const [left,top,right,bottom]=best;
      const dx=Math.max(left,Math.min(x,right))-x,dy=Math.max(top,Math.min(y,bottom))-y;
      element.style.setProperty('--label-left',`${left-x+18}px`);
      element.style.setProperty('--label-top',`${top-y+18}px`);
      element.style.setProperty('--leader-angle',`${Math.atan2(dy,dx)}rad`);
      element.style.setProperty('--leader-length',`${Math.max(0,Math.hypot(dx,dy)-8)}px`);
    }
  }
  function projectLayers(){
    if(!map)return;
    drawScope();
    const centre=map.getCenter().lng;
    const labels=[];
    const nearby=(longitude,reference)=>longitude+360*Math.round((reference-longitude)/360);
    for(const row of vessels)marine.get(row.mmsi)?.marker.setLatLng([row.latitude,nearby(row.longitude,centre)]);
    for(const row of rows){
      const entry=aircraft.get(row.icao);if(!entry)continue;
      const longitude=nearby(row.longitude,centre);
      entry.marker.setLatLng([row.latitude,longitude]);
      if(flatRadar){
        const element=entry.marker.getElement?.();
        if(element){
          labels.push({element,point:map.latLngToContainerPoint(entry.marker.getLatLng()),
            priority:row.icao===selection?2:row.map_emergency||row.conflict?1:0});
        }
      }
      const trail=(row.trail||[]).filter(point=>Number.isFinite(point[0])&&Number.isFinite(point[1])).map(point=>[point[0],point[1]]);
      if(trail.length)trail.push([row.latitude,row.longitude]);
      // Work backwards from the current marker to keep tracks continuous at the date line.
      let reference=longitude;
      for(let i=trail.length-1;i>=0;i--){trail[i][1]=nearby(trail[i][1],reference);reference=trail[i][1];}
      entry.trail.setLatLngs(trail);
    }
    if(labels.length)placeRadarLabels(labels);
    if(antenna&&stationKey){
      const [latitude,longitude]=stationKey.split(',').map(Number);
      const station=[latitude,nearby(longitude,centre)];
      antenna.setLatLng(station);
      for(const ring of rangeRings)ring.setLatLng(station);
    }
  }
  function focus(icao){
    const entry=aircraft.get(icao)||flarm.get(icao);if(!entry)return;
    requestAnimationFrame(()=>{map.invalidateSize({pan:true,animate:false});map.panTo(entry.marker.getLatLng());});
  }
  function fit(){
    const pointsRows=[...rows,...flarmTracks,...vessels];if(!pointsRows.length)return;
    const longitudes=pointsRows.map(row=>(row.longitude+360)%360).sort((a,b)=>a-b);
    let gap=-1,start=longitudes[0];
    for(let i=0;i<longitudes.length;i++){const next=longitudes[(i+1)%longitudes.length]+(i===longitudes.length-1?360:0);if(next-longitudes[i]>gap){gap=next-longitudes[i];start=next%360;}}
    const points=pointsRows.map(row=>{let longitude=(row.longitude+360)%360;if(longitude<start)longitude+=360;return [row.latitude,longitude];});
    map.closePopup();map.fitBounds(points,{padding:[55,55],paddingTopLeft:[55,flatRadar?55:155],maxZoom:pointsRows.length===1?9:11});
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
    if(map&&lastRows)update(lastRows,lastConfig,selection,flarmTracks,unavailable);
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
  return {init,update,focus,resize,setKey,getVisual,drawRadarSymbol,setShipping,focusShip,bounds,setViewMode};
})();
