/* Selected-aircraft telemetry and explicitly requested public aircraft photos. */
'use strict';
const AircraftDetails=(()=>{
  let panelRoot=null;
  const byId=id=>{
    if(!panelRoot)return document.getElementById(id);
    if(panelRoot.id===id)return panelRoot;
    const scoped=typeof panelRoot.querySelector==='function'?panelRoot.querySelector('#'+id):null;
    if(scoped)return scoped;
    const doc=panelRoot.ownerDocument||document;
    return doc.getElementById(id)||(doc===document?null:document.getElementById(id));
  };
  const ownerDocument=()=>panelRoot?.ownerDocument||document;
  const element=tag=>ownerDocument().createElement(tag);
  const textNode=value=>ownerDocument().createTextNode(value);
  const fields=new Map();
  let selected='',snapshot=null,history=[],input='',lost=false,receivedAt=0,generation=0,inFlight=0,flarmTrack=null,selectionIdentity=null;
  let loadDetail,onClose,lookupPhotos,lookupAirframes,airframesEnabled,restoreFocus;
  let apiOnlySelection=false,layoutState={version:1,sections:{},fields:{},sectionOrder:{},fieldOrder:{},favourites:[],groups:[],density:'comfortable',columns:'one',textSize:'standard'},layoutDialog=null;
  let detailError='',connectionFailed=false;
  let planeFinderSection=null,planeFinderRows=new Map(),planeFinderAge=null;
  let planeFinderRegistration=null,planeFinderPhotoButton=null,planeFinderPhotoStatus=null,planeFinderPhotoList=null,planeFinderPageLink=null;
  let photoRequest=null,photoResult=null,photoError='',photoAttemptedTarget=null;
  let renderedPhotoRequest,renderedPhotoResult,renderedPhotoError;
  let airframesSection,airframesStatus,airframesReferenceSource,airframesList,airframesFlightSource,airframesFlightMessage,airframesFlightList,airframesMessages;
  const apiSections=new Map();let favouritesSection=null,favouritesList=null;
  let airframesAttempted='',airframesRequest=null,airframesResult=null,airframesError='',airframesLookupState='idle';
  const present=value=>value!==undefined&&value!==null&&value!=='';
  const number=(value,unit='',digits=0)=>Number.isFinite(value)?value.toLocaleString(undefined,{maximumFractionDigits:digits})+(unit?' '+unit:''):'Unavailable';
  const ageText=seconds=>seconds<60?Math.round(seconds)+'s ago':seconds<3600?Math.floor(seconds/60)+'m '+Math.round(seconds%60)+'s ago':Math.floor(seconds/3600)+'h ago';
  const emergencyNames=['No emergency reported','General emergency','Medical / lifeguard','Minimum fuel','No communications','Unlawful interference','Downed aircraft','Reserved'];
  const groups=[
    ['Identity & status',false,[
      ['icao','ICAO24 address','text'],['squawk','Squawk','text'],['wake_vortex','Emitter category','text'],['category','Category code','category'],
      ['on_ground','Flight state','ground'],['emergency_state','Emergency status','emergency']
    ]],
    ['Position',false,[
      ['latitude','Latitude','coordinate'],['longitude','Longitude','coordinate'],['distance_nm','Distance from antenna','distance']
    ]],
    ['Flight measurements',false,[
      ['altitude_baro','Barometric altitude','feet'],['altitude_gnss','GNSS altitude','feet'],['altitude','Reported altitude','feet'],
      ['groundspeed','Ground speed','knots'],['indicated_airspeed','Indicated airspeed','knots'],['true_airspeed','True airspeed','knots'],['mach','Mach','mach'],
      ['track','Ground track','degrees'],['true_track','True track','degrees'],['heading','Heading','heading'],['magnetic_heading','Magnetic heading','degrees'],
      ['vertical_rate','Vertical rate','vertical'],['baro_vertical_rate','Barometric vertical rate','vertical'],['gnss_vertical_rate','GNSS vertical rate','vertical'],['inertial_vertical_rate','Inertial vertical rate','vertical'],
      ['geo_minus_baro','GNSS minus barometric altitude','feet'],['roll','Roll angle','degrees'],['track_rate','Track rate','turn']
    ]],
    ['Reported targets & modes',true,[
      ['selected_altitude','Selected altitude','feet'],['selected_altitude_source','Selected altitude source','text'],['selected_altitude_mcp','MCP selected altitude','feet'],['selected_altitude_fms','FMS selected altitude','feet'],['target_altitude_source','Target altitude source','text'],
      ['selected_heading','Selected heading','degrees'],['baro_pressure_setting','Pressure setting','pressure'],['autopilot','Autopilot','boolean'],['vnav_mode','VNAV','boolean'],['lnav_mode','LNAV','boolean'],['altitude_hold_mode','Altitude hold','boolean'],['approach_mode','Approach mode','boolean']
    ]],
    ['Signal integrity & capability',true,[
      ['version','ADS-B version','code'],['nac_p','Position accuracy (NACp)','quality'],['nac_v','Velocity accuracy (NACv)','quality'],['nuc_p','Legacy NUCp code (from typecode)','quality'],['sil','Source integrity (SIL)','quality'],
      ['sil_supplement','SIL supplement','code'],['nic_b','NIC B / SAF bit','code'],['nic_supplement_a','NIC supplement A','code'],['nic_baro','Barometric integrity bit','code'],['hrd','Heading reference','reference'],['capability_class','Capability bitfield','hex'],['operational_mode','Operational bitfield','hex'],
      ['tcas_operational','TCAS operational','boolean'],['acas_operational','ACAS operational','boolean'],['issued_ra','Resolution advisory issued','boolean'],['ra_terminated','Resolution advisory terminated','boolean'],['multiple_threat','Multiple threats','boolean']
    ]]
  ];
  function init(loader,close,photoLookup,airframesLookup,airframesLookupEnabled){
    panelRoot=document.getElementById('aircraft-details');
    loadDetail=loader;onClose=close;lookupPhotos=photoLookup;
    lookupAirframes=airframesLookup;airframesEnabled=airframesLookupEnabled;
    const root=byId('detail-fields');
    for(const [title,collapsed,descriptors] of groups){
      const section=element(collapsed?'details':'section');section.className='detail-section';section.dataset.layoutTitle=title;
      section.dataset.layoutSection='receiver-'+title.toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'');section.dataset.layoutParent='details';section.dataset.layoutTitle=title;
      const heading=element(collapsed?'summary':'h3');heading.textContent=title;heading.dataset.layoutCaption='';section.append(heading);
      if(title==='Signal integrity & capability'){const note=element('p');note.className='detail-help';note.textContent='Broadcast codes and flags; these are not signal strength or reception percentages.';section.append(note);}
      const list=element('dl');list.className='detail-data';
      for(const [key,label,format] of descriptors){
        const row=element('div');row.className='detail-data-row';row.dataset.detailField=key;
        const term=element('dt');term.textContent=label;
        const definition=element('dd'),value=element('span'),age=element('small');
        value.className='detail-value';age.className='detail-field-age';definition.append(value,age);row.append(term,definition);list.append(row);
        fields.set(key,{row,value,age,format});
      }
      section.append(list);root.append(section);
      if(title==='Position')root.append(byId('detail-history-panel'));
    }
    planeFinderSection=element('details');planeFinderSection.className='detail-section';planeFinderSection.dataset.layoutSection='planefinder';planeFinderSection.dataset.layoutParent='details';planeFinderSection.dataset.layoutTitle='Aircraft reference details and photos';
    const planeFinderHeading=element('summary');planeFinderHeading.textContent='Aircraft reference details and photos';planeFinderHeading.dataset.layoutCaption='';
    const planeFinderHelp=element('p');planeFinderHelp.className='detail-help';
    planeFinderHelp.textContent='Aircraft identity and route metadata supplied by Plane Finder.';
    const planeFinderList=element('dl');planeFinderList.className='detail-data';
    for(const [key,label] of [['registration','Registration'],['type','Aircraft type'],['flight_number','Flight number'],['route','Route']]){
      const row=element('div');row.className='detail-data-row';row.dataset.providerField=key;row.dataset.detailField='planefinder.'+key;
      const term=element('dt');term.textContent=label;
      const definition=element('dd');definition.textContent='Not reported';row.append(term,definition);planeFinderList.append(row);
      planeFinderRows.set(key,{row,value:definition});
    }
    planeFinderAge=element('p');planeFinderAge.className='detail-help';
    planeFinderAge.setAttribute('role','status');
    planeFinderSection.append(planeFinderHeading,planeFinderHelp,planeFinderList,planeFinderAge);
    const photoHelp=element('p');photoHelp.className='detail-help';
    photoHelp.textContent='Credited public photos are looked up in the background when a live aircraft has a provider registration.';
    planeFinderPhotoButton=element('button');
    planeFinderPhotoButton.type='button';planeFinderPhotoButton.className='secondary';
    planeFinderPhotoButton.textContent='Try public photos again';
    planeFinderPhotoButton.addEventListener('click',requestPlaneFinderPhoto);
    planeFinderPhotoStatus=element('p');planeFinderPhotoStatus.className='detail-help';planeFinderPhotoStatus.setAttribute('role','status');planeFinderPhotoStatus.setAttribute('aria-live','polite');
    planeFinderPhotoList=element('div');planeFinderPhotoList.className='aircraft-photo-list';
    planeFinderPageLink=element('a');planeFinderPageLink.textContent='Open Plane Finder aircraft page';planeFinderPageLink.target='_blank';planeFinderPageLink.rel='noopener noreferrer';planeFinderPageLink.hidden=true;
    planeFinderSection.append(photoHelp,planeFinderPhotoButton,planeFinderPhotoStatus,planeFinderPhotoList,planeFinderPageLink);
    planeFinderSection.hidden=true;planeFinderSection.open=true;root.insertBefore(planeFinderSection,root.firstChild);
    airframesSection=element('details');airframesSection.className='detail-section airframes-aircraft-details';airframesSection.dataset.layoutSection='airframes';airframesSection.dataset.layoutParent='details';airframesSection.dataset.layoutTitle='Airframes reference & flight';
    airframesSection.open=true;
    const airframesHeading=element('summary');airframesHeading.textContent='Airframes aircraft information';airframesHeading.dataset.layoutCaption='';
    const airframesHelp=element('p');airframesHelp.className='detail-help';
    airframesHelp.textContent='Airframes reference data is provided by Airframes.io and its community of feeders. Radio observations below come from your local decoders.';
    airframesStatus=element('p');airframesStatus.className='detail-help';
    airframesStatus.setAttribute('role','status');airframesStatus.setAttribute('aria-live','polite');
    airframesReferenceSource=element('p');airframesReferenceSource.className='detail-help airframes-reference-source';
    airframesList=element('dl');airframesList.className='detail-data airframes-aircraft-list';airframesList.dataset.layoutFieldGroup='airframes-reference';
    const flightHeading=element('h4');flightHeading.textContent='Flight information';
    airframesFlightSource=element('p');airframesFlightSource.className='detail-help airframes-flight-source';
    airframesFlightMessage=element('p');airframesFlightMessage.className='detail-help airframes-flight-message';
    airframesFlightList=element('dl');airframesFlightList.className='detail-data airframes-flight-list';airframesFlightList.dataset.layoutFieldGroup='airframes-flight';
    airframesMessages=element('div');airframesMessages.className='airframes-aircraft-messages';
    airframesSection.append(airframesHeading,airframesHelp,airframesStatus,airframesReferenceSource,airframesList,flightHeading,airframesFlightSource,airframesFlightMessage,airframesFlightList,airframesMessages);
    airframesSection.hidden=true;root.insertBefore(airframesSection,planeFinderSection);
    const extra=element('details');extra.className='detail-section';extra.dataset.layoutSection='additional-data';extra.dataset.layoutParent='details';extra.dataset.layoutTitle='Additional received data';
    const summary=element('summary');summary.textContent='Additional received data';summary.dataset.layoutCaption='';
    const list=element('dl');list.className='detail-data';list.id='detail-extra-fields';extra.append(summary,list);root.append(extra);
    favouritesSection=element('section');favouritesSection.className='detail-section detail-favourites';favouritesSection.dataset.layoutSection='favourites';favouritesSection.dataset.layoutParent='details';favouritesSection.dataset.layoutTitle='My favourites';
    const favouritesHeading=element('h3');favouritesHeading.dataset.layoutCaption='';favouritesHeading.textContent='My favourites';
    const favouritesHelp=element('p');favouritesHelp.className='detail-help';favouritesHelp.textContent='A personal view of fields selected from other sections.';
    favouritesList=element('dl');favouritesList.className='detail-data';favouritesSection.append(favouritesHeading,favouritesHelp,favouritesList);root.prepend(favouritesSection);
    byId('details-close').onclick=()=>closePanel(true);
    ownerDocument().addEventListener('keydown',event=>{if(event.key==='Escape'&&selected){if(layoutDialog?.open){event.preventDefault();layoutDialog.close();return;}event.preventDefault();closePanel(true);}});
    byId('details-customise').addEventListener('click',openLayoutEditor);
    initializeLayout();
    new ResizeObserver(()=>{if(selected)drawHistory();}).observe(panelRoot);
  }
  const layoutStorageKey='frw-aircraft-details-layout-v1';
  const layoutSections=()=>panelRoot&&typeof panelRoot.querySelectorAll==='function'?[...panelRoot.querySelectorAll('[data-layout-section]')]:[];
  function layoutFieldGroups(section){
    const groups=new Map();
    for(const field of (typeof section?.querySelectorAll==='function'?section.querySelectorAll('[data-detail-field]'):[])){
      if(field.closest('[data-layout-section]')!==section)continue;
      const list=field.parentElement,key=list.dataset.layoutFieldGroup||list.id||section.dataset.layoutSection;
      if(!groups.has(key))groups.set(key,{key,list,fields:[]});groups.get(key).fields.push(field);
    }
    return [...groups.values()];
  }
  function layoutFields(section){return layoutFieldGroups(section).flatMap(group=>group.fields);}
  function layoutLabelNode(section){return typeof section?.querySelector==='function'?section.querySelector('[data-layout-caption],h3,summary,.detail-source>span'):null;}
  function layoutTitle(section){
    const title=layoutLabelNode(section);
    return title?.textContent?.trim()||section.dataset.layoutTitle||section.dataset.layoutSection||'Details';
  }
  function readLayout(){
    try{
      const saved=ownerDocument().defaultView?.localStorage?.getItem(layoutStorageKey);
      if(!saved)return {version:1,sections:{},fields:{},sectionOrder:{},fieldOrder:{},favourites:[],groups:[],density:'comfortable',columns:'one',textSize:'standard'};
      const value=JSON.parse(saved);
      if(!value||value.version!==1||typeof value!=='object')throw new Error('Invalid layout');
      return {version:1,sections:value.sections&&typeof value.sections==='object'?value.sections:{},fields:value.fields&&typeof value.fields==='object'?value.fields:{},
        sectionOrder:value.sectionOrder&&typeof value.sectionOrder==='object'?value.sectionOrder:{},fieldOrder:value.fieldOrder&&typeof value.fieldOrder==='object'?value.fieldOrder:{},
        favourites:Array.isArray(value.favourites)?value.favourites.filter(key=>typeof key==='string').slice(0,400):[],
        groups:Array.isArray(value.groups)?value.groups.filter(group=>group&&typeof group.id==='string'&&typeof group.title==='string')
          .slice(0,12).map(group=>({id:group.id.slice(0,60),title:group.title.slice(0,80),visible:group.visible!==false,
            fields:Array.isArray(group.fields)?[...new Set(group.fields.filter(key=>typeof key==='string'))].slice(0,400):[]})):[],
        density:value.density==='compact'?'compact':'comfortable',columns:value.columns==='two'?'two':'one',
        textSize:['large','extra-large'].includes(value.textSize)?value.textSize:'standard'};
    }catch{return {version:1,sections:{},fields:{},sectionOrder:{},fieldOrder:{},favourites:[],groups:[],density:'comfortable',columns:'one',textSize:'standard'};}
  }
  function saveLayout(){
    try{ownerDocument().defaultView?.localStorage?.setItem(layoutStorageKey,JSON.stringify(layoutState));}
    catch(error){console.warn('Aircraft detail layout could not be saved in this browser.',error);}
  }
  function ordered(items,order){
    const rank=new Map((Array.isArray(order)?order:[]).map((key,index)=>[key,index]));
    return [...items].sort((a,b)=>(rank.get(a.dataset.layoutSection??a.dataset.detailField)??Infinity)-
      (rank.get(b.dataset.layoutSection??b.dataset.detailField)??Infinity));
  }
  function moveSectionNodes(parent,nodes,order){
    if(!nodes.length)return;
    const arranged=ordered(nodes,order);
    if(arranged.every((node,index)=>node===nodes[index]))return;
    const first=nodes[0];let anchor=first;
    for(const node of arranged){parent.insertBefore(node,anchor);anchor=node.nextElementSibling;}
  }
  function applyLayout(){
    if(!panelRoot)return;
    panelRoot.dataset.layoutDensity=layoutState.density;
    panelRoot.dataset.layoutColumns=layoutState.columns;
    panelRoot.dataset.layoutTextSize=layoutState.textSize;
    for(const section of layoutSections()){
      const id=section.dataset.layoutSection,config=layoutState.sections[id]||{},customGroup=layoutState.groups.find(group=>'custom-group-'+group.id===id);
      const hasVisibility=customGroup||Object.prototype.hasOwnProperty.call(config,'visible');
      const fieldsInSection=layoutFields(section);
      const apiModeDefaultHidden=apiOnlySelection&&(
        id==='history'||id==='planefinder'||id==='airframes'||id==='footnote'||
        id.startsWith('receiver-')&&!fieldsInSection.some(field=>present(snapshot?.[field.dataset.detailField]))||
        id==='summary'&&!present(snapshot?.altitude_baro)&&!present(snapshot?.altitude)&&!present(snapshot?.groundspeed));
      // Provider sections and history are hidden dynamically before this pass.
      // Do not carry that state into the next aircraft/API selection.
      section.hidden=customGroup?customGroup.visible===false:hasVisibility?config.visible===false:apiModeDefaultHidden;
      const title=layoutLabelNode(section);
      if(title){
        if(!title.dataset.layoutOriginal)title.dataset.layoutOriginal=section.dataset.layoutTitle||title.textContent.trim();
        title.textContent=customGroup?customGroup.title:(typeof config.label==='string'&&config.label.trim()?config.label.trim().slice(0,80):title.dataset.layoutOriginal);
      }
      for(const group of layoutFieldGroups(section)){
        for(const field of group.fields){
          const key=field.dataset.detailField,fieldConfig=layoutState.fields[key]||{},term=field.querySelector('dt');
          field.hidden=fieldConfig.visible===false;
          if(term){
            if(!term.dataset.layoutOriginal)term.dataset.layoutOriginal=term.textContent.trim();
            term.textContent=typeof fieldConfig.label==='string'&&fieldConfig.label.trim()?fieldConfig.label.trim().slice(0,100):term.dataset.layoutOriginal;
          }
        }
        moveSectionNodes(group.list,group.fields,layoutState.fieldOrder[group.key]);
      }
    }
    for(const parent of [byId('detail-scroll'),byId('detail-fields')]){
      if(!parent?.children)continue;
      const nodes=[...parent.children].filter(node=>node.dataset?.layoutSection);
      const parentId=nodes[0]?.dataset.layoutParent;
      if(parentId)moveSectionNodes(parent,nodes,layoutState.sectionOrder[parentId]);
    }
  }
  function initializeLayout(){
    layoutState=readLayout();
    layoutDialog=element('dialog');layoutDialog.className='detail-layout-dialog';
    layoutDialog.setAttribute('aria-labelledby','detail-layout-title');
    layoutDialog.addEventListener('click',event=>{if(event.target===layoutDialog)layoutDialog.close();});
    layoutDialog.addEventListener('close',()=>applyLayout());
    panelRoot.append(layoutDialog);
    applyLayout();
  }
  function editorButton(label,action,className='secondary'){
    const button=element('button');button.type='button';button.className=className;button.textContent=label;
    button.addEventListener('click',action);return button;
  }
  function moveOrder(items,id,delta){
    const index=items.indexOf(id),next=index+delta;
    if(index<0||next<0||next>=items.length)return;
    [items[index],items[next]]=[items[next],items[index]];
  }
  function currentFieldsForSection(section){return layoutFields(section);}
  function createGroupId(){
    try{return ownerDocument().defaultView.crypto.randomUUID();}
    catch{return 'group-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,10);}
  }
  function flattenApiFields(value,prefix='',fields=[],depth=0){
    if(fields.length>=300||depth>6)return fields;
    if(value===null||value===undefined)return fields;
    if(typeof value==='object'){
      if(Array.isArray(value)){
        const primitives=value.filter(item=>item===null||['string','number','boolean'].includes(typeof item));
        if(primitives.length===value.length&&primitives.length)return flattenApiFields(primitives.join(', '),prefix,fields,depth+1);
        value.slice(0,80).forEach((item,index)=>flattenApiFields(item,prefix+' '+(index+1),fields,depth+1));
        return fields;
      }
      for(const [key,item] of Object.entries(value)){
        if(/(?:token|secret|credential|authorization|api.?key|client.?id|password|row.?id)/i.test(key)||
            ['provider','received_at'].includes(key.toLowerCase()))continue;
        flattenApiFields(item,prefix?prefix+' · '+key:key,fields,depth+1);
      }
      return fields;
    }
    if(typeof value==='number'&&!Number.isFinite(value))return fields;
    if(!['string','number','boolean'].includes(typeof value))return fields;
    fields.push({path:prefix||'Value',label:prefix||'Value',rawValue:value,value:String(value).slice(0,600)});
    return fields;
  }
  function apiKindLabel(kind){return kind==='flights'?'Named flight':'Regional position';}
  function apiProviderLabel(provider){
    return ({opensky:'OpenSky',flightaware:'FlightAware','planefinder':'Plane Finder'})[provider]||cleanApiText(provider,60)||'External provider';
  }
  function cleanApiText(value,limit=120){return typeof value==='string'?value.replace(/[\s\u0000-\u001f]+/g,' ').trim().slice(0,limit):'';}
  function renderApiData(row){
    const sources=apiOnlySelection||(!lost&&isLiveReceiverSelection(row,input))
      ?row?.api_data&&typeof row.api_data==='object'?row.api_data:{}:{};
    const active=new Set(),root=byId('detail-fields');
    for(const kind of ['positions','flights']){
      const latestByProvider=new Map();
      for(const record of (Array.isArray(sources[kind])?sources[kind]:[])){
        if(!record||typeof record!=='object')continue;
        const provider=cleanApiText(record.provider,40).toLowerCase()||'provider',previous=latestByProvider.get(provider);
        if(!previous||(Number.isFinite(record.received_at)&&(!Number.isFinite(previous.received_at)||record.received_at>previous.received_at)))latestByProvider.set(provider,record);
      }
      for(const [provider,record] of latestByProvider){
        const recordData=record.row;
        if(!recordData||typeof recordData!=='object'||Array.isArray(recordData))continue;
        const id='api-data-'+kind+'-'+provider.replace(/[^a-z0-9]+/g,'-');
        active.add(id);
        let section=apiSections.get(id);
        if(!section){
          section=element('section');section.className='detail-section api-data-aircraft-section';section.dataset.layoutSection=id;section.dataset.layoutParent='details';
          section.dataset.layoutTitle=apiProviderLabel(provider)+' · '+apiKindLabel(kind);
          const heading=element('h3');heading.dataset.layoutCaption='';
          const source=element('p');source.className='detail-help api-data-source';
          const list=element('dl');list.className='detail-data';
          section.append(heading,source,list);
          apiSections.set(id,{section,heading,source,list});
        }
        const parts=apiSections.get(id),providerLabel=apiProviderLabel(provider);
        parts.heading.textContent=providerLabel+' · '+apiKindLabel(kind);
        const formatter=globalThis.ApiData?.formatDetailField||ownerDocument().defaultView?.ApiData?.formatDetailField;
        const received=Number.isFinite(record.received_at)&&typeof formatter==='function'
          ?formatter('received_at',record.received_at):null;
        const timestamp=received?.value||(Number.isFinite(record.received_at)?new Date(record.received_at*1000).toLocaleString():'Time not supplied');
        parts.source.textContent=providerLabel+' API result · '+(received?.label||'received')+' '+timestamp;
        parts.list.replaceChildren();
        const flattened=flattenApiFields(recordData);
        flattened.forEach(field=>{
          const rowNode=element('div');rowNode.className='detail-data-row';
          const key='api-data.'+kind+'.'+provider+'.'+field.path;
          rowNode.dataset.detailField=key;
          const formatted=typeof formatter==='function'?formatter(field.path,field.rawValue):null;
          const term=element('dt');term.textContent=formatted?.label||field.label;
          const value=element('dd');value.textContent=formatted?.value??field.value;
          rowNode.append(term,value);parts.list.append(rowNode);
        });
        root.insertBefore(section,planeFinderSection);
      }
    }
    for(const [id,item] of apiSections){if(!active.has(id)){item.section.remove();apiSections.delete(id);}}
  }
  function renderFavourites(){
    if(!favouritesSection)return;
    favouritesList.replaceChildren();
    const keys=Array.isArray(layoutState.favourites)?layoutState.favourites:[];
    const rank=new Map(keys.map((key,index)=>[key,index]));
    const rows=new Map([...(typeof panelRoot.querySelectorAll==='function'?panelRoot.querySelectorAll('[data-detail-field]'):[])].map(row=>[row.dataset.detailField,row]));
    const favoriteOrder=layoutState.fieldOrder.favourites||[];
    const active=keys.filter(key=>rows.has(key)).sort((a,b)=>{
      const aOrder=favoriteOrder.indexOf(a),bOrder=favoriteOrder.indexOf(b);
      return (aOrder<0?rank.get(a):aOrder)-(bOrder<0?rank.get(b):bOrder);
    });
    for(const key of active){
      const original=rows.get(key),term=original.querySelector('dt'),value=original.querySelector('.detail-value')||original.querySelector('dd'),age=original.querySelector('.detail-field-age');
      const row=element('div');row.className='detail-data-row';row.dataset.detailFavouriteRef=key;
      const name=element('dt');name.textContent=layoutState.fields[key]?.label||term?.textContent||key;
      const definition=element('dd'),displayValue=element('span');displayValue.className='detail-value';displayValue.textContent=value?.textContent||'Not available';definition.append(displayValue);
      if(age?.textContent){const note=element('small');note.className='detail-field-age';note.textContent=age.textContent;definition.append(note);}
      row.append(name,definition);favouritesList.append(row);
    }
    const config=layoutState.sections.favourites||{};
    favouritesSection.hidden=config.visible===false||active.length===0;
    const title=layoutLabelNode(favouritesSection);
    if(title){if(!title.dataset.layoutOriginal)title.dataset.layoutOriginal='My favourites';title.textContent=config.label?.trim()||title.dataset.layoutOriginal;}
  }
  const customGroupSections=new Map();
  function renderCustomGroups(){
    const root=byId('detail-fields'),active=new Set();
    const sourceRows=new Map([...(typeof panelRoot.querySelectorAll==='function'?panelRoot.querySelectorAll('[data-detail-field]'):[])].map(row=>[row.dataset.detailField,row]));
    for(const group of layoutState.groups||[]){
      const id='custom-group-'+group.id;active.add(id);
      let section=customGroupSections.get(id);
      if(!section){
        section=element('section');section.className='detail-section detail-custom-group';section.dataset.layoutSection=id;section.dataset.layoutParent='details';section.dataset.layoutTitle=group.title;
        const heading=element('h3');heading.dataset.layoutCaption='';const list=element('dl');list.className='detail-data';
        section.append(heading,list);customGroupSections.set(id,section);
      }
      section.querySelector('dl').replaceChildren();
      const groupOrder=layoutState.fieldOrder['group:'+group.id]||group.fields;
      const orderedKeys=[...group.fields].sort((a,b)=>{
        const aOrder=groupOrder.indexOf(a),bOrder=groupOrder.indexOf(b);
        return (aOrder<0?Infinity:aOrder)-(bOrder<0?Infinity:bOrder);
      });
      for(const key of orderedKeys){
        const original=sourceRows.get(key);if(!original)continue;
        const term=original.querySelector('dt'),value=original.querySelector('.detail-value')||original.querySelector('dd'),age=original.querySelector('.detail-field-age');
        const row=element('div');row.className='detail-data-row';row.dataset.detailCustomRef=key;
        const name=element('dt');name.textContent=layoutState.fields[key]?.label||term?.textContent||key;
        const definition=element('dd');definition.textContent=value?.textContent||'Not available';
        if(age?.textContent){const note=element('small');note.className='detail-field-age';note.textContent=age.textContent;definition.append(note);}
        row.append(name,definition);section.querySelector('dl').append(row);
      }
      let emptyState=section.querySelector('.detail-help');
      if(!section.querySelector('dl').children.length){
        if(!emptyState){emptyState=element('p');emptyState.className='detail-help';section.append(emptyState);}
        emptyState.textContent='The selected fields are not available for this aircraft.';
      }else emptyState?.remove();
      root.insertBefore(section,planeFinderSection);
    }
    for(const [id,section] of customGroupSections){if(!active.has(id)){section.remove();customGroupSections.delete(id);}}
  }
  function openLayoutEditor(){
    if(!layoutDialog)return;
    const draft=JSON.parse(JSON.stringify(layoutState));
    const renderEditor=()=>{
      layoutDialog.replaceChildren();
      const heading=element('h2');heading.id='detail-layout-title';heading.textContent='Customise aircraft details';
      const intro=element('p');intro.textContent='Choose the sections and fields you want, then arrange their order and labels.';
      const options=element('div');options.className='detail-layout-options';
      const densityLabel=element('label');densityLabel.textContent='Spacing';const density=element('select');
      for(const [value,label] of [['comfortable','Comfortable'],['compact','Compact']]){const option=element('option');option.value=value;option.textContent=label;density.append(option);}density.value=draft.density;
      density.addEventListener('change',()=>draft.density=density.value);densityLabel.append(density);
      const columnsLabel=element('label');columnsLabel.textContent='Field layout';const columns=element('select');
      for(const [value,label] of [['one','Single column'],['two','Two columns']]){const option=element('option');option.value=value;option.textContent=label;columns.append(option);}columns.value=draft.columns;
      columns.addEventListener('change',()=>draft.columns=columns.value);columnsLabel.append(columns);
      const textSizeLabel=element('label');textSizeLabel.textContent='Text size';const textSize=element('select');
      for(const [value,label] of [['standard','Standard'],['large','Large'],['extra-large','Extra large']]){const option=element('option');option.value=value;option.textContent=label;textSize.append(option);}textSize.value=draft.textSize;
      textSize.addEventListener('change',()=>draft.textSize=textSize.value);textSizeLabel.append(textSize);
      options.append(densityLabel,columnsLabel,textSizeLabel);layoutDialog.append(heading,intro,options);
      const customGroupPanel=element('section');customGroupPanel.className='detail-layout-custom-groups';
      const customGroupHeading=element('h3');customGroupHeading.textContent='Custom field groups';
      const customGroupIntro=element('p');customGroupIntro.textContent='Collect fields from receiver and provider sections into named views.';
      customGroupPanel.append(customGroupHeading,customGroupIntro);
      (draft.groups||[]).forEach((group,index)=>{
        const card=element('section');card.className='detail-layout-card';
        const header=element('div');header.className='detail-layout-card-heading';
        const showLabel=element('label'),show=element('input');show.type='checkbox';show.checked=group.visible!==false;
        show.addEventListener('change',()=>group.visible=show.checked);showLabel.append(show,ownerDocument().createTextNode('Show'));
        const nameLabel=element('label');nameLabel.className='detail-layout-title-input';nameLabel.textContent='Group name';
        const name=element('input');name.type='text';name.maxLength=80;name.value=group.title;name.setAttribute('aria-label','Custom group name');
        name.addEventListener('input',()=>group.title=name.value);nameLabel.append(name);
        const up=editorButton('Move up',()=>{moveOrder(draft.groups,group,-1);renderEditor();});
        const down=editorButton('Move down',()=>{moveOrder(draft.groups,group,1);renderEditor();});
        const remove=editorButton('Remove group',()=>{draft.groups=draft.groups.filter(item=>item.id!==group.id);renderEditor();});
        up.disabled=index===0;down.disabled=index===draft.groups.length-1;
        header.append(showLabel,nameLabel,up,down);card.append(header,remove);
        const pinned=element('details');const summary=element('summary');summary.textContent='Fields in this group ('+group.fields.length+')';pinned.append(summary);
        const members=element('div');members.className='detail-layout-pinned-order';
        const memberKeys=[...group.fields],fieldOrder=draft.fieldOrder['group:'+group.id]||memberKeys;
        memberKeys.sort((a,b)=>(fieldOrder.indexOf(a)<0?Infinity:fieldOrder.indexOf(a))-(fieldOrder.indexOf(b)<0?Infinity:fieldOrder.indexOf(b)));
        for(const key of memberKeys){
          const row=[...panelRoot.querySelectorAll('[data-detail-field]')].find(item=>item.dataset.detailField===key);
          const label=row?.querySelector('dt')?.dataset.layoutOriginal||key;
          const line=element('div');line.className='detail-layout-field';
          const fieldName=element('span');fieldName.textContent=label;
          const moveUp=editorButton('↑',()=>{moveOrder(memberKeys,key,-1);draft.fieldOrder['group:'+group.id]=memberKeys;renderEditor();});
          moveUp.setAttribute('aria-label','Move '+label+' up within '+group.title);
          const moveDown=editorButton('↓',()=>{moveOrder(memberKeys,key,1);draft.fieldOrder['group:'+group.id]=memberKeys;renderEditor();});
          moveDown.setAttribute('aria-label','Move '+label+' down within '+group.title);
          const removeField=editorButton('Remove',()=>{group.fields=group.fields.filter(item=>item!==key);renderEditor();});
          line.append(fieldName,moveUp,moveDown,removeField);members.append(line);
        }
        pinned.append(members);card.append(pinned);customGroupPanel.append(card);
      });
      customGroupPanel.append(editorButton('Add custom field group',()=>{
        if(draft.groups.length>=12)return;
        draft.groups.push({id:createGroupId(),title:'New field group',visible:true,fields:[]});renderEditor();
      },'secondary'));
      layoutDialog.append(customGroupPanel);
      const list=element('div');list.className='detail-layout-section-list';
      const sections=layoutSections().filter(section=>section.dataset.layoutSection!=='layout-editor');
      const parents=new Map();for(const section of sections){const parent=section.dataset.layoutParent||'details';if(!parents.has(parent))parents.set(parent,[]);parents.get(parent).push(section);}
      for(const [parentId,parentSections] of parents){
        const order=draft.sectionOrder[parentId]||parentSections.map(section=>section.dataset.layoutSection);
        const arranged=[...parentSections].sort((a,b)=>(order.indexOf(a.dataset.layoutSection)<0?Infinity:order.indexOf(a.dataset.layoutSection))-(order.indexOf(b.dataset.layoutSection)<0?Infinity:order.indexOf(b.dataset.layoutSection)));
        const groupTitle=element('h3');groupTitle.textContent=parentId==='primary'?'Overview':parentId==='details'?'Detail sections':'Sections';
        list.append(groupTitle);
        arranged.forEach(section=>{
          const id=section.dataset.layoutSection,config=draft.sections[id]||(draft.sections[id]={});
          const customGroup=draft.groups.find(group=>'custom-group-'+group.id===id);
          const card=element('section');card.className='detail-layout-card';
          const top=element('div');top.className='detail-layout-card-heading';
          const shownLabel=element('label');const shown=element('input');shown.type='checkbox';shown.checked=customGroup?customGroup.visible!==false:config.visible!==false;
          shown.addEventListener('change',()=>{if(customGroup)customGroup.visible=shown.checked;else config.visible=shown.checked;});shownLabel.append(shown,ownerDocument().createTextNode('Show'));
          const titleLabel=element('label');titleLabel.className='detail-layout-title-input';titleLabel.textContent='Title';
          const titleInput=element('input');titleInput.type='text';titleInput.maxLength=80;titleInput.value=customGroup?.title||(typeof config.label==='string'?config.label:layoutTitle(section));
          titleInput.setAttribute('aria-label','Section title for '+layoutTitle(section));titleInput.addEventListener('input',()=>{if(customGroup)customGroup.title=titleInput.value;else config.label=titleInput.value;});
          titleLabel.append(titleInput);const moveUp=editorButton('Move up',()=>{const ids=arranged.map(item=>item.dataset.layoutSection);moveOrder(ids,id,-1);draft.sectionOrder[parentId]=ids;renderEditor();});
          const moveDown=editorButton('Move down',()=>{const ids=arranged.map(item=>item.dataset.layoutSection);moveOrder(ids,id,1);draft.sectionOrder[parentId]=ids;renderEditor();});
          top.append(shownLabel,titleLabel,moveUp,moveDown);card.append(top);
          if(customGroup)card.append(editorButton('Remove group',()=>{draft.groups=draft.groups.filter(item=>item.id!==customGroup.id);draft.sectionOrder[parentId]=arranged.map(item=>item.dataset.layoutSection).filter(key=>key!==id);renderEditor();}));
          const currentGroups=layoutFieldGroups(section);
          for(const fieldGroup of currentGroups){
            const currentFields=fieldGroup.fields;
            const disclosure=element('details');const summary=element('summary');summary.textContent='Fields ('+currentFields.length+')';disclosure.append(summary);
            const fieldsList=element('div');fieldsList.className='detail-layout-field-list';
            const fieldOrder=draft.fieldOrder[fieldGroup.key]||currentFields.map(field=>field.dataset.detailField);
            const arrangedFields=[...currentFields].sort((a,b)=>(fieldOrder.indexOf(a.dataset.detailField)<0?Infinity:fieldOrder.indexOf(a.dataset.detailField))-(fieldOrder.indexOf(b.dataset.detailField)<0?Infinity:fieldOrder.indexOf(b.dataset.detailField)));
            arrangedFields.forEach(field=>{
              const key=field.dataset.detailField,fieldConfig=draft.fields[key]||(draft.fields[key]={});
              const line=element('div');line.className='detail-layout-field';
              const visibleLabel=element('label'),visible=element('input');visible.type='checkbox';visible.checked=fieldConfig.visible!==false;
              visible.addEventListener('change',()=>fieldConfig.visible=visible.checked);visibleLabel.append(visible,ownerDocument().createTextNode('Show'));
              const favoriteLabel=element('label'),favorite=element('input');favorite.type='checkbox';favorite.checked=draft.favourites.includes(key);
              favorite.addEventListener('change',()=>{draft.favourites=draft.favourites.filter(item=>item!==key);if(favorite.checked)draft.favourites.push(key);});
              favoriteLabel.append(favorite,ownerDocument().createTextNode('Pin'));
              const groupChoices=element('details');groupChoices.className='detail-layout-group-choices';
              const groupSummary=element('summary');groupSummary.textContent='Add to custom groups';groupChoices.append(groupSummary);
              for(const customGroup of draft.groups){
                const groupLabel=element('label'),groupInput=element('input');groupInput.type='checkbox';groupInput.checked=customGroup.fields.includes(key);
                groupInput.addEventListener('change',()=>{
                  customGroup.fields=customGroup.fields.filter(item=>item!==key);
                  if(groupInput.checked)customGroup.fields.push(key);
                });
                groupLabel.append(groupInput,ownerDocument().createTextNode(customGroup.title));groupChoices.append(groupLabel);
              }
              const name=field.querySelector('dt')?.dataset.layoutOriginal||field.querySelector('dt')?.textContent||key;
              const label=element('input');label.type='text';label.maxLength=100;label.value=typeof fieldConfig.label==='string'?fieldConfig.label:name;label.dataset.layoutFieldKey=key;label.setAttribute('aria-label','Display label for '+name);label.addEventListener('input',()=>{
                fieldConfig.label=label.value;
                const term=field.querySelector('dt');
                if(term)term.textContent=label.value.trim()||term.dataset.layoutOriginal||name;
              });
              const up=editorButton('↑',()=>{const ids=arrangedFields.map(item=>item.dataset.detailField);moveOrder(ids,key,-1);draft.fieldOrder[fieldGroup.key]=ids;renderEditor();});up.setAttribute('aria-label','Move '+name+' up');
              const down=editorButton('↓',()=>{const ids=arrangedFields.map(item=>item.dataset.detailField);moveOrder(ids,key,1);draft.fieldOrder[fieldGroup.key]=ids;renderEditor();});down.setAttribute('aria-label','Move '+name+' down');
              line.append(visibleLabel,favoriteLabel,label,up,down);fieldsList.append(line,groupChoices);
            });
            disclosure.append(fieldsList);card.append(disclosure);
          }
          if(draft.favourites.some(key=>currentFieldsForSection(section).some(field=>field.dataset.detailField===key))){
            const pinned=element('div');pinned.className='detail-layout-pinned-order';
            const pinnedTitle=element('h4');pinnedTitle.textContent='Favourites order';pinned.append(pinnedTitle);
            const favouriteKeys=draft.favourites.filter(key=>currentFieldsForSection(section).some(field=>field.dataset.detailField===key));
            const favoriteOrder=draft.fieldOrder.favourites||[...draft.favourites];
            favouriteKeys.sort((a,b)=>(favoriteOrder.indexOf(a)<0?Infinity:favoriteOrder.indexOf(a))-(favoriteOrder.indexOf(b)<0?Infinity:favoriteOrder.indexOf(b)));
            favouriteKeys.forEach(key=>{
              const pinName=currentFieldsForSection(section).find(field=>field.dataset.detailField===key)?.querySelector('dt')?.dataset.layoutOriginal||key;
              const line=element('div');line.className='detail-layout-field';
              const name=element('span');name.textContent=pinName;
              const up=editorButton('↑',()=>{const ids=[...draft.favourites];const order=draft.fieldOrder.favourites||[...draft.favourites];moveOrder(order,key,-1);draft.fieldOrder.favourites=order;renderEditor();});up.setAttribute('aria-label','Move favourite '+pinName+' up');
              const down=editorButton('↓',()=>{const order=draft.fieldOrder.favourites||[...draft.favourites];moveOrder(order,key,1);draft.fieldOrder.favourites=order;renderEditor();});down.setAttribute('aria-label','Move favourite '+pinName+' down');
              line.append(name,up,down);pinned.append(line);
            });
            card.append(pinned);
          }
          list.append(card);
        });
      }
      layoutDialog.append(list);
      const actions=element('div');actions.className='detail-layout-actions';
      const cancel=editorButton('Cancel',()=>layoutDialog.close());
      const reset=editorButton('Reset layout',()=>{layoutState={version:1,sections:{},fields:{},sectionOrder:{},fieldOrder:{},favourites:[],groups:[],density:'comfortable',columns:'one',textSize:'standard'};saveLayout();renderCustomGroups();applyLayout();renderFavourites();layoutDialog.close();});
      const save=editorButton('Save layout',()=>{
        for(const input of layoutDialog.querySelectorAll('[data-layout-field-key]')){
          const key=input.dataset.layoutFieldKey;
          if(key)draft.fields[key]={...(draft.fields[key]||{}),label:input.value};
        }
        layoutState=draft;saveLayout();renderCustomGroups();applyLayout();renderFavourites();layoutDialog.close();
      },'primary');
      actions.append(reset,cancel,save);layoutDialog.append(actions);
    };
    renderEditor();layoutDialog.showModal();
  }
  function select(icao,row,source,userInitiated=false){
    apiOnlySelection=false;
    flarmTrack=null;
    const previous=snapshot;
    const changed=selected!==icao;
    const replaced=Boolean(!changed&&selectionIdentity&&encounterChanged(selectionIdentity,row));
    if(changed||replaced){generation++;inFlight=0;if(changed){snapshot=null;history=[];}clearPlaneFinderPhoto();clearAirframesLookup();if(changed){restoreFocus=ownerDocument().activeElement;byId('detail-scroll').scrollTop=0;}}
    selected=icao;input=source;lost=!row;detailError='';connectionFailed=false;
    if(row){
      const hasApiData=Object.prototype.hasOwnProperty.call(row,'api_data');
      snapshot=!changed&&!replaced&&isLiveReceiverSelection(row,source)&&!hasApiData&&previous?.api_data!==undefined
        ?{...row,api_data:previous.api_data}:isLiveReceiverSelection(row,source)?row:withoutApiData(row);
      receivedAt=Date.now()/1000;
    }
    selectionIdentity=makeSelectionIdentity(row,userInitiated);
    byId('aircraft-details').hidden=false;ownerDocument().body.classList.add('details-open');
    render();
    if(userInitiated)requestAirframesOnSelection(row);
    if(changed)byId('details-close').focus({preventScroll:true});
    refresh();
  }
  function selectFlarm(track){
    apiOnlySelection=false;
    flarmTrack=track||null;
    const id='FLARM:'+String(track?.id||'');
    const changed=selected!==id;
    if(changed){generation++;inFlight=0;history=[];clearPlaneFinderPhoto();clearAirframesLookup();restoreFocus=ownerDocument().activeElement;byId('detail-scroll').scrollTop=0;}
    selected=id;input='flarm';lost=!track;connectionFailed=false;detailError='';selectionIdentity=null;
    snapshot=track?{icao:'',source:'flarm',callsign:track.callsign||track.registration||'Nearby aircraft',data_source:'FLARM secondary receiver',last_seen:track.observed_at,seen:Number.isFinite(track.observed_at)?Math.max(0,Date.now()/1000-track.observed_at):0,
      altitude_baro:Number.isFinite(track.altitude_m)?track.altitude_m*3.280839895:undefined,
      groundspeed:track.ground_speed_kts,track:track.heading_deg}:null;
    receivedAt=Date.now()/1000;byId('aircraft-details').hidden=false;ownerDocument().body.classList.add('details-open');render();
    if(changed)byId('details-close').focus({preventScroll:true});
  }
  function closePanel(returnFocus=false){
    if(!selected)return;
    const previous=selected;
    selected='';generation++;inFlight=0;flarmTrack=null;selectionIdentity=null;apiOnlySelection=false;clearPlaneFinderPhoto();clearAirframesLookup();byId('aircraft-details').hidden=true;ownerDocument().body.classList.remove('details-open');
    onClose();
    if(returnFocus){
      const target=restoreFocus?.isConnected?restoreFocus:[...ownerDocument().querySelectorAll('.icao')].find(node=>node.textContent===previous)||byId('airspace-map');
      target.focus({preventScroll:true});
    }
  }
  function inspectApiResult(detail){
    if(!detail||typeof detail!=='object')return;
    const apiData=detail.api_data&&typeof detail.api_data==='object'?detail.api_data:null;
    const explicitKind=detail.kind==='flights'||detail.type==='flight'?'flights':detail.kind==='positions'||detail.type==='position'?'positions':'';
    const kind=explicitKind||(Array.isArray(apiData?.flights)&&apiData.flights.length?'flights':'positions');
    const records=Array.isArray(apiData?.[kind])?apiData[kind]:[];
    const selectedRecord=records.find(record=>!detail.provider||record?.provider===detail.provider)||records[0]||null;
    const source=selectedRecord?.row&&typeof selectedRecord.row==='object'&&!Array.isArray(selectedRecord.row)?selectedRecord.row:
      detail.row&&typeof detail.row==='object'&&!Array.isArray(detail.row)?detail.row:detail;
    const provider=cleanApiText(detail.provider||selectedRecord?.provider||source.provider,40).toLowerCase()||
      cleanApiText(detail.data_source,40).toLowerCase()||'provider';
    const receivedAtValue=Number.isFinite(detail.received_at)?detail.received_at:
      Number.isFinite(selectedRecord?.received_at)?selectedRecord.received_at:source.received_at;
    const normalizedApiData=apiData||{positions:kind==='positions'?[{provider,received_at:receivedAtValue,row:source}]:[],
      flights:kind==='flights'?[{provider,received_at:receivedAtValue,row:source}]:[]};
    const identity=cleanApiText(source.icao24||source.icao||source.callsign||source.ident||source.registration||'',40)||'result';
    generation++;inFlight=0;history=[];clearPlaneFinderPhoto();clearAirframesLookup();restoreFocus=ownerDocument().activeElement;byId('detail-scroll').scrollTop=0;
    selected='API:'+provider+':'+identity;input='api-data';apiOnlySelection=true;flarmTrack=null;selectionIdentity=null;lost=false;connectionFailed=false;detailError='';
    const sourceName=cleanApiText(detail.data_source,80)||apiProviderLabel(provider)+' API Data';
    snapshot={...source,source:'api-data',data_source:sourceName,api_data:normalizedApiData,provider,api_kind:kind,received_at:receivedAtValue};
    receivedAt=Date.now()/1000;
    byId('aircraft-details').hidden=false;ownerDocument().body.classList.add('details-open');render();
  }
  function update(rows,source){
    if(!selected||apiOnlySelection)return;
    if(flarmTrack)return;
    input=source;connectionFailed=false;const row=rows.find(item=>item.icao===selected);lost=!row;
    if(row){
      const encounterReplaced=observeSelectionEncounter(row),previous=snapshot;
      discardStaleFlight(row);
      const current=isLiveReceiverSelection(row,source);
      const hasApiData=Object.prototype.hasOwnProperty.call(row,'api_data');
      snapshot=current&&!encounterReplaced&&!hasApiData&&previous?.api_data!==undefined
        ?{...row,api_data:previous.api_data}:current?row:withoutApiData(row);
      receivedAt=Date.now()/1000;
    }
    const localSelection=Boolean(row&&!lost&&input!=='iq-file'&&input!=='practice'&&input!=='flarm'&&row.source!=='fr24-api'&&row.source!=='practice'&&row.source!=='radarcape-http');
    if(!localSelection&&airframesRequest){airframesRequest.controller?.abort();airframesRequest=null;airframesLookupState='unavailable';airframesError='';}
    render();
  }
  async function refresh(){
    if(flarmTrack||apiOnlySelection||snapshot?.source==='radarcape-http')return;
    if(!selected||inFlight===generation+1)return;
    const id=selected,requestGeneration=generation;inFlight=generation+1;
    try{
      const detail=await loadDetail(id);
      if(selected!==id||generation!==requestGeneration)return;
      const encounterReplaced=observeSelectionEncounter(detail),previous=snapshot;
      discardStaleFlight(detail);
      const current=isLiveReceiverSelection(detail,input);
      const hasApiData=Object.prototype.hasOwnProperty.call(detail,'api_data');
      snapshot=current&&!encounterReplaced&&!hasApiData&&previous?.api_data!==undefined
        ?{...detail,api_data:previous.api_data}:current?detail:withoutApiData(detail);
      history=Array.isArray(detail.history)?detail.history.slice(-300):[];receivedAt=Date.now()/1000;lost=false;detailError='';render();
    }catch(error){
      if(selected!==id||generation!==requestGeneration)return;
      if(error.status===404){lost=true;detailError='';}
      else detailError='Details temporarily unavailable. Receiver status continues to update when connected.';
      render();
    }finally{if(generation===requestGeneration)inFlight=0;}
  }
  function connectionError(){if(selected&&!apiOnlySelection){connectionFailed=true;render();}}
  function makeSelectionIdentity(row,explicit){
    return {icao:selected,callsign:cleanAirframesText(row?.callsign,64).toUpperCase(),firstSeen:Number.isFinite(row?.first_seen)?row.first_seen:null,explicit:Boolean(explicit)};
  }
  function isLiveReceiverSelection(row,source){
    return Boolean(row&&source!=='iq-file'&&source!=='practice'&&source!=='flarm'&&
      row.source!=='fr24-api'&&row.source!=='practice'&&row.source!=='flarm'&&row.source!=='radarcape-http');
  }
  function withoutApiData(row){
    if(!row||!Object.prototype.hasOwnProperty.call(row,'api_data'))return row;
    const clean={...row};delete clean.api_data;return clean;
  }
  function encounterChanged(identity,row){
    if(!identity||!row)return false;
    const callsign=cleanAirframesText(row.callsign,64).toUpperCase();
    if(identity.callsign&&callsign&&identity.callsign!==callsign)return true;
    return Number.isFinite(identity.firstSeen)&&Number.isFinite(row.first_seen)&&identity.firstSeen!==row.first_seen;
  }
  function observeSelectionEncounter(row){
    if(!row||!selected)return false;
    if(!selectionIdentity||selectionIdentity.icao!==selected){selectionIdentity=makeSelectionIdentity(row,false);return false;}
    if(encounterChanged(selectionIdentity,row)){
      const hadFlightInformation=Boolean(airframesResult?.flight);
      generation++;inFlight=0;clearPlaneFinderPhoto();clearAirframesLookup();
      if(hadFlightInformation)airframesLookupState='stale';
      selectionIdentity=makeSelectionIdentity(row,false);
      return true;
    }
    if(!selectionIdentity.callsign)selectionIdentity.callsign=cleanAirframesText(row.callsign,64).toUpperCase();
    if(!Number.isFinite(selectionIdentity.firstSeen)&&Number.isFinite(row.first_seen))selectionIdentity.firstSeen=row.first_seen;
    return false;
  }
  function flightIdentityChanged(row,result=airframesResult){
    if(!row||!result)return false;
    const expectedCallsign=cleanAirframesText(result.callsign,64).toUpperCase();
    const currentCallsign=cleanAirframesText(row.callsign,64).toUpperCase();
    if(expectedCallsign&&currentCallsign&&expectedCallsign!==currentCallsign)return true;
    return Number.isFinite(result.first_seen)&&Number.isFinite(row.first_seen)&&result.first_seen!==row.first_seen;
  }
  function discardStaleFlight(row){
    if(!airframesResult?.flight||!flightIdentityChanged(row))return;
    airframesResult={...airframesResult,flight:{state:'stale',source:cleanAirframesText(airframesResult.flight.source,100)||'Airframes',message:'Flight information was cleared because the received callsign or aircraft encounter changed.'}};
    airframesLookupState='stale';
  }
  function clearAirframesLookup(){airframesAttempted='';airframesRequest?.controller?.abort();airframesRequest=null;airframesResult=null;airframesError='';airframesLookupState='idle';if(airframesSection)airframesSection.hidden=true;}
  function cleanAirframesText(value,limit=400){return typeof value==='string'?value.replace(/[\s\u0000-\u001f]+/g,' ').trim().slice(0,limit):'';}
  function requestAirframesOnSelection(row){
    const id=/^[0-9A-F]{6}$/i.test(selected)?selected.toUpperCase():'';
    const locallyReceived=Boolean(id&&row&&!lost&&!connectionFailed&&input!=='iq-file'&&input!=='practice'&&input!=='flarm'&&row.source!=='fr24-api'&&row.source!=='practice'&&row.source!=='radarcape-http');
    if(!locallyReceived){airframesLookupState='unavailable';render();return;}
    if(typeof airframesEnabled==='function'&&airframesEnabled()===false){airframesRequest?.controller?.abort();airframesRequest=null;airframesResult=null;airframesLookupState='disabled';airframesError='';if(planeFinderRegistration?.provider==='airframes')clearPlaneFinderPhoto();render();return;}
    if(typeof lookupAirframes!=='function'){airframesLookupState='unavailable';render();return;}
    if(airframesRequest?.id===id&&airframesRequest.generation===generation)return;
    airframesAttempted=id;airframesLookupState='loading';airframesResult=null;airframesError='';
    const controller=typeof AbortController==='function'?new AbortController():null;
    const requestState={id,generation,controller};airframesRequest=requestState;
    render();
    let request;
    try{request=lookupAirframes(id,{signal:controller?.signal});}
    catch(error){airframesRequest=null;airframesLookupState='error';airframesError=cleanAirframesText(error?.message||'Airframes aircraft lookup could not be completed.');render();return;}
    if(!request||typeof request.then!=='function'){
      airframesRequest=null;airframesLookupState='error';airframesError='Airframes aircraft lookup could not be completed.';render();return;
    }
    request.then(result=>{
      if(airframesRequest!==requestState||generation!==requestState.generation||selected!==id)return;
      airframesRequest=null;
      if(result&&typeof result==='object'&&!Array.isArray(result)){
        airframesResult=result;
        discardStaleFlight(snapshot||row);
        const referenceState=result.airframes?.state,flightState=result.flight?.state;
        const flightMissing=result.flight===null||flightState==='not_found'||flightState==='unmatched';
        airframesLookupState=referenceState==='disabled'?'disabled':referenceState==='error'&&flightState!=='ready'?'error':
          referenceState==='not_found'&&flightMissing?'not_found':'complete';
        if(airframesLookupState==='error')airframesError=cleanAirframesText(result.airframes?.message||result.flight?.message||result.message||'Airframes aircraft lookup could not be completed.');
      }else{airframesLookupState='error';airframesError='Airframes returned an unexpected aircraft response.';}
      render();
    }).catch(error=>{
      if(airframesRequest!==requestState||generation!==requestState.generation||selected!==id)return;
      airframesRequest=null;airframesLookupState='error';airframesError=cleanAirframesText(error?.message||'Airframes aircraft lookup could not be completed.');render();
    });
  }
  function renderAirframes(row){
    if(!airframesSection)return;
    const rowMessages=Array.isArray(row?.radio_messages)?row.radio_messages:[];
    const localMessages=rowMessages.filter(message=>message&&typeof message==='object').slice(-8);
    const id=/^[0-9A-F]{6}$/i.test(selected)?selected.toUpperCase():'';
    const locallyReceived=!lost&&!connectionFailed&&input!=='iq-file'&&input!=='practice'&&input!=='flarm'&&row?.source!=='fr24-api'&&row?.source!=='practice'&&row?.source!=='radarcape-http'&&Boolean(id);
    const enabled=typeof airframesEnabled==='function'&&airframesEnabled();
    airframesList.replaceChildren();airframesMessages.replaceChildren();
    const records=[],localRecords=[];
    const data=airframesResult?.airframes?.airframe;
    airframesReferenceSource.textContent='';
    if(data&&typeof data==='object'&&!Array.isArray(data)){
      const source=cleanAirframesText(data.source,80);
      airframesReferenceSource.textContent=source?'Airframe reference fields from '+source+'.':'Airframe reference fields returned by Airframes.io.';
      for(const [key,label] of [['tail','Registration'],['iata','IATA code'],['icao_type','ICAO aircraft type'],['type','Aircraft type'],['description','Description'],['manufacturer','Manufacturer'],['manufacturer_model','Manufacturer model'],['model','Model'],['owner','Owner'],['military','Military'],['faa_pia','FAA privacy address status'],['pia','Privacy ICAO address'],['faa_ladd','FAA limited aircraft display status'],['ladd','Limited aircraft display'],['updated_at','Airframes record updated'],['date_first_seen','First seen by Airframes'],['date_last_seen','Last seen by Airframes']]){
        const value=data[key];
        if((typeof value==='string'&&value.trim())||typeof value==='boolean')records.push([label,typeof value==='string'?cleanAirframesText(value,280):value?'Yes':'No']);
      }
    }
    const radioMatch=row?.radio_source;
    if(radioMatch&&typeof radioMatch==='object'&&!Array.isArray(radioMatch)){
      for(const [key,label] of [['protocol','Matched radio protocol'],['registration','Radio registration'],['flight_number','Radio flight number'],['route','Radio route'],['origin','Origin'],['destination','Destination'],['type','Radio aircraft type'],['name','Radio name']]){
        const value=radioMatch[key];if(typeof value==='string'&&value.trim())localRecords.push([label,cleanAirframesText(value,280)]);
      }
    }
    const airframesRegistration=validRegistration(airframesResult?.photo_registration);
    if(airframesRegistration&&locallyReceived&&selectionIdentity?.explicit===true&&!encounterChanged(selectionIdentity,row)){
      const next={icao:id,registration:airframesRegistration,provider:'airframes'};
      if(planeFinderRegistration?.icao!==next.icao||planeFinderRegistration?.registration!==next.registration||planeFinderRegistration?.provider!==next.provider){
        clearPlaneFinderPhoto();planeFinderRegistration=next;planeFinderPageLink.hidden=true;
        photoAttemptedTarget=next.icao+'|'+next.registration+'|'+next.provider;
        requestPlaneFinderPhoto();
      }
      planeFinderSection.hidden=false;
      planeFinderAge.textContent='Registration supplied by Airframes · public photo lookup';
      renderPlaneFinderPhotos();
    }
    airframesFlightList.replaceChildren();
    const flight=airframesResult?.flight;
    const flightFields=[];
    if(flight&&typeof flight==='object'&&!Array.isArray(flight)){
      for(const [key,label] of [['flight_number','Flight number'],['airline','Airline'],['airline_reference','Airline reference (callsign directory)'],['flight_status','Flight status'],['flight_updated_at','Flight information updated']]){
        const value=cleanAirframesText(flight[key],180);if(value)flightFields.push([label,value]);
      }
      for(const [key,nameKey,label] of [['origin','origin_name','Origin'],['destination','destination_name','Destination']]){
        const code=cleanAirframesText(flight[key],48),name=cleanAirframesText(flight[nameKey],120);
        const value=code&&name?code+' · '+name:name||code;if(value)flightFields.push([label,value]);
      }
      for(const [key,kindKey,label] of [['departure_time','departure_time_kind','Departure'],['arrival_time','arrival_time_kind','Arrival']]){
        const value=cleanAirframesText(flight[key],180);if(value){const kind=cleanAirframesText(flight[kindKey],48);flightFields.push([kind?label+' ('+kind+')':label,value]);}
      }
      const source=cleanAirframesText(flight.source,100);
      airframesFlightSource.textContent=source?(flight.state==='ready'?'Active flight information supplied by ':'Flight reference information supplied by ')+source+'.':'';
      airframesFlightMessage.textContent=flightFields.length?'':cleanAirframesText(flight.message,240);
    }else{airframesFlightSource.textContent='';airframesFlightMessage.textContent='';}
    for(const [label,value] of flightFields){const rowNode=element('div'),term=element('dt'),definition=element('dd');rowNode.className='detail-data-row';rowNode.dataset.detailField='airframes.flight.'+label.toLowerCase().replace(/[^a-z0-9]+/g,'.');term.textContent=label;definition.textContent=value;rowNode.append(term,definition);airframesFlightList.append(rowNode);}
    for(const [label,value] of records){const rowNode=element('div'),term=element('dt'),definition=element('dd');rowNode.className='detail-data-row';rowNode.dataset.detailField='airframes.reference.'+label.toLowerCase().replace(/[^a-z0-9]+/g,'.');term.textContent=label;definition.textContent=value;rowNode.append(term,definition);airframesList.append(rowNode);}
    if(localRecords.length){
      const heading=element('h4');heading.textContent='Matched details from your local radio messages';airframesMessages.append(heading);
      const localList=element('dl');localList.className='detail-data';
      for(const [label,value] of localRecords){const rowNode=element('div'),term=element('dt'),definition=element('dd');rowNode.className='detail-data-row';term.textContent=label;definition.textContent=value;rowNode.append(term,definition);localList.append(rowNode);}
      airframesMessages.append(localList);
    }
    if(localMessages.length){
      const heading=element('h4');heading.textContent='Messages decoded by your local radio sources';airframesMessages.append(heading);
      for(const message of localMessages){
        const line=element('p');
        const parts=[];
        for(const key of ['protocol','message_type','callsign','registration','flight','frequency'])if(typeof message[key]==='string'&&message[key].trim())parts.push(cleanAirframesText(message[key],96));
        for(const key of ['latitude','longitude','altitude_ft','speed','track'])if(Number.isFinite(message[key]))parts.push(`${key.replace('_',' ')} ${message[key]}`);
        line.textContent=parts.join(' · ')||'Decoded radio message';airframesMessages.append(line);
      }
    }
    if(!locallyReceived){airframesStatus.textContent='Airframes lookups are available only after selecting a locally received aircraft while connected to a live receiver.';}
    else if(!enabled){airframesStatus.textContent='Airframes aircraft lookups are turned off in Airframes settings.';}
    else if(airframesRequest){airframesStatus.textContent='Looking up aircraft and flight information…';}
    else if(airframesError){airframesStatus.textContent=airframesError;}
    else if(airframesLookupState==='stale'){airframesStatus.textContent='Flight information was cleared because the local aircraft callsign or encounter changed. Select this aircraft again to look up current information.';}
    else if(airframesLookupState==='disabled'){airframesStatus.textContent='Airframes aircraft lookups are turned off in Airframes settings.';}
    else if(records.length&&flightFields.length){airframesStatus.textContent='Airframe reference and flight information returned by Airframes.io.';}
    else if(records.length&&(flight===null||['not_found','unmatched'].includes(flight?.state))){airframesStatus.textContent='Airframe reference information returned by Airframes.io. No active flight was matched.';}
    else if(records.length&&flight?.state==='error'){airframesStatus.textContent='Airframe reference information returned by Airframes.io. Flight information is unavailable: '+cleanAirframesText(flight.message,160);}
    else if(records.length){airframesStatus.textContent='Airframe reference information returned by Airframes.io.';}
    else if(flightFields.length){airframesStatus.textContent='Flight information returned by '+(cleanAirframesText(flight?.source,100)||'Airframes.io')+'.';}
    else if(airframesLookupState==='not_found'){airframesStatus.textContent='No Airframes aircraft reference or flight match was found for this ICAO24 address.';}
    else if(airframesAttempted===id&&airframesLookupState==='complete'){
      const referenceMissing=airframesResult?.airframes?.state==='not_found';
      const flightMissing=airframesResult?.flight===null||['not_found','unmatched'].includes(airframesResult?.flight?.state);
      airframesStatus.textContent=referenceMissing&&flightMissing?'No Airframes aircraft reference or flight match was found for this ICAO24 address.':referenceMissing?'No aircraft reference record matched this ICAO24 address.':flightMissing?'No active flight was matched for this aircraft.':'No additional Airframes aircraft or flight details were returned.';
    }
    else if(airframesAttempted===id){airframesStatus.textContent='Airframes did not return additional aircraft or flight details for this selection.';}
    else{airframesStatus.textContent='Select this aircraft to request Airframes reference and flight information.';}
    airframesSection.hidden=!locallyReceived&&!localMessages.length;
  }
  function sourceLabel(){
    const source=snapshot?.data_source||'Source not reported';
    if(input==='flarm')return 'FLARM · secondary receiver';
    if(input==='iq-file')return 'Recorded '+source;
    if(input==='usb')return source==='ADS-B'?'Terrestrial ADS-B':'Terrestrial '+source;
    const receiver={'beast-tcp':'Beast TCP','beast-serial':'Beast serial','avr-tcp':'AVR TCP','avr-serial':'AVR serial','sbs-tcp':'SBS TCP'}[input];
    return receiver?source+' via '+receiver:source;
  }
  function fieldAge(key){
    const time=snapshot?.field_times?.[key];
    if(Number.isFinite(time))return Math.max(0,Date.now()/1000-time);
    const age=snapshot?.field_ages?.[key];
    if(Number.isFinite(age))return Math.max(0,age+Date.now()/1000-receivedAt);
    if(['latitude','longitude','distance_nm'].includes(key)&&Number.isFinite(snapshot?.position_time))return Math.max(0,Date.now()/1000-snapshot.position_time);
    return null;
  }
  function display(key,value,format){
    if(!present(value))return 'Not received';
    switch(format){
      case 'feet':return number(value,'ft');case 'knots':return number(value,'kt',1);case 'degrees':return number(value,'°',1);case 'distance':return number(value,'NM',1);
      case 'coordinate':return Number.isFinite(value)?value.toFixed(6):'Unavailable';case 'vertical':return number(value,'ft/min');case 'pressure':return number(value,'hPa',1);case 'turn':return number(value,'°/s',2);
      case 'mach':return Number.isFinite(value)?value.toFixed(3):'Unavailable';case 'boolean':return value?'On / yes':'Off / no';case 'ground':return value?'On ground':'Airborne';
      case 'emergency':return emergencyNames[value]||'Code '+value;case 'reference':return value===0?'True north':value===1?'Magnetic north':'Code '+value;
      case 'quality':return value===0?'0 · unknown / unavailable':'Code '+value;case 'code':return String(value);case 'hex':return Number.isInteger(value)?'0x'+value.toString(16).toUpperCase():'Unavailable';
      case 'category':return String(value)+(present(snapshot.category_typecode)?' · typecode '+snapshot.category_typecode:'');
      case 'heading':return number(value,'°',1)+(snapshot.hrd===0?' true':snapshot.hrd===1?' magnetic':'');
      default:return Array.isArray(value)?value.join(', '):String(value);
    }
  }
  function render(){
    if(!selected)return;
    const row=snapshot||{icao:selected};
    const providerIdentity=apiOnlySelection?row.icao24||row.icao||row.callsign||row.ident||row.registration||apiProviderLabel(row.provider):'';
    byId('detail-callsign').textContent=apiOnlySelection?(present(row.callsign)?cleanApiText(row.callsign,64):cleanApiText(providerIdentity,64)):present(row.callsign)?String(row.callsign).trim():selected;
    byId('detail-subtitle').textContent=apiOnlySelection?apiProviderLabel(row.provider)+' · '+apiKindLabel(row.api_kind)+' · provider result only':row.source==='flarm'?'FLARM local track · not an ICAO24 identity':row.source==='radarcape-http'?'ICAO24 '+selected+' · Radarcape snapshot':present(row.callsign)?'ICAO24 '+selected:'Callsign not received';
    byId('detail-source').textContent=sourceLabel();
    const seen=Number.isFinite(row.last_seen)?Math.max(0,Date.now()/1000-row.last_seen):Number.isFinite(row.seen)?row.seen+Date.now()/1000-receivedAt:null;
    byId('detail-last-seen').textContent=seen===null?'Waiting for a report':'Last received '+ageText(seen);
    byId('detail-reception').textContent=apiOnlySelection?'External API result':connectionFailed?'Connection interrupted':lost?'Signal lost':input==='flarm'?'FLARM nearby traffic':row.source==='radarcape-http'?'Radarcape aircraft-list snapshot':input==='iq-file'?'Recorded reception':seen>15?'Reception quiet':'Receiving';
    byId('detail-reception').className='detail-reception'+(lost||connectionFailed?' is-lost':'');
    byId('detail-lost').hidden=!lost;
    byId('detail-fetch-error').textContent=connectionFailed?'The local receiver connection is interrupted. Showing the last received values.':detailError;
    byId('detail-fetch-error').hidden=!connectionFailed&&!detailError;
    byId('detail-message-count').textContent=apiOnlySelection?'Received '+(Number.isFinite(row.received_at)?new Date(row.received_at*1000).toLocaleString():'time not supplied'):row.source==='flarm'?'Local FLARM observation':row.source==='radarcape-http'?'Read-only aircraft-list snapshot':Number.isFinite(row.messages)?number(row.messages)+' messages received':'Waiting for messages';
    if(apiOnlySelection){planeFinderSection.hidden=true;airframesSection.hidden=true;clearPlaneFinderPhoto();}
    else renderPlaneFinder(row);
    const ignored=new Set(['icao','messages','first_seen','last_seen','seen','trail','history','position_time','field_times','field_ages','field_sources','data_source','radarcape_data','snapshot_received_at','callsign','altitude_source','vr_source','category_typecode']);
    const labels={df:'Downlink format (DF)',typecode:'ADS-B typecode',subtype:'Message subtype',bds:'Decoded BDS register',bds_candidates:'Ambiguous BDS candidates',supported_bds:'Supported BDS registers',receiver_clock_ticks:'Receiver 12 MHz clock ticks',last_raw_frame:'Last raw Mode S frame',sbs_msg_type:'SBS transmission type',sbs_session_id:'SBS session ID',sbs_aircraft_id:'SBS aircraft ID',sbs_flight_id:'SBS flight ID',sbs_generated:'SBS generated timestamp',sbs_logged:'SBS logged timestamp',altitude_unspecified:'Altitude (source unspecified)',vertical_rate_unspecified:'Vertical rate (source unspecified)'};
    for(const key of new Set([...Object.keys(row),...Object.keys(row.field_times||{})])){
      if(fields.has(key)||ignored.has(key)||key==='api_data')continue;
      const value=row[key];if(present(value)&&typeof value==='object'&&!Array.isArray(value))continue;
      const item=element('div');item.className='detail-data-row';item.dataset.detailField=key;
      const term=element('dt');term.textContent=labels[key]||key.replaceAll('_',' ').replace(/^./,letter=>letter.toUpperCase());
      const definition=element('dd'),valueNode=element('span'),age=element('small');valueNode.className='detail-value';age.className='detail-field-age';definition.append(valueNode,age);item.append(term,definition);byId('detail-extra-fields').append(item);
      fields.set(key,{row:item,value:valueNode,age,format:typeof value==='boolean'?'boolean':'text'});
    }
    for(const [key,entry] of fields){
      const value=key==='icao'?(row.source==='flarm'?null:selected):row[key],age=fieldAge(key),hasValue=present(value);
      const stale=lost||connectionFailed||(age!==null&&!hasValue);
      entry.row.classList.toggle('is-stale',stale);entry.row.classList.toggle('is-unavailable',!hasValue);
      entry.value.textContent=hasValue?display(key,value,entry.format):age!==null?'Stale · unavailable':'Not received';
      let note=age===null?'':ageText(age);
      if((lost||connectionFailed)&&key!=='icao')note='Last known'+(note?' · '+note:'');
      if(key==='altitude'&&row.altitude_source)note+=(note?' · ':'')+row.altitude_source;
      if(key==='vertical_rate'&&row.vr_source)note+=(note?' · ':'')+row.vr_source;
      entry.age.textContent=note;
      const provenance=row.field_sources?.[key];entry.row.title=provenance?'Received via '+provenance:'';
    }
    const altitude=present(row.altitude_baro)?row.altitude_baro:row.altitude;
    byId('detail-altitude-value').textContent=present(altitude)?number(altitude,'ft'):'Not received';
    byId('detail-altitude-label').textContent=present(row.altitude_baro)?'BAROMETRIC ALTITUDE':'REPORTED ALTITUDE';
    byId('detail-speed-value').textContent=present(row.groundspeed)?number(row.groundspeed,'kt',1):'Not received';
    byId('detail-summary-values').classList.toggle('is-stale',lost||connectionFailed);
    drawHistory();
    if(!apiOnlySelection)renderAirframes(row);
    renderApiData(row);
    renderCustomGroups();
    applyLayout();
    renderFavourites();
  }
  function renderPlaneFinder(row){
    const metadata=row?.planefinder;
    if(!metadata||typeof metadata!=='object'||Array.isArray(metadata)||['fr24-api','flarm'].includes(row?.source)||lost||!freshPlaneFinderMetadata(metadata)){
      planeFinderSection.hidden=true;planeFinderPageLink.hidden=true;
      if(planeFinderRegistration?.provider!=='airframes')clearPlaneFinderPhoto();
      return;
    }
    let populated=false;
    for(const [key,entry] of planeFinderRows){
      const value=metadata[key];
      const text=typeof value==='string'?value.replace(/[\s\u0000-\u001f]+/g,' ').trim().slice(0,160):'';
      entry.value.textContent=text||'Not reported';entry.row.classList.toggle('is-unavailable',!text);
      populated ||= !!text;
    }
    const stamp=metadata.received_at;
    const age=Number.isFinite(stamp)?Math.max(0,Date.now()/1000-stamp):null;
    const provider=typeof metadata.provider==='string'?metadata.provider.replace(/[\s\u0000-\u001f]+/g,' ').trim().slice(0,80):'Plane Finder';
    planeFinderAge.textContent=provider+' metadata'+(age===null?' · received time unavailable':' · received '+ageText(age));
    const registration=validRegistration(metadata.registration);
    const airframesRegistration=validRegistration(airframesResult?.photo_registration);
    const photoRegistration=airframesRegistration||registration;
    const identity=String(row.icao||'');
    const nextTarget=photoRegistration&&/^[0-9A-F]{6}$/.test(identity)?{icao:identity,registration:photoRegistration,provider:airframesRegistration?'airframes':'planefinder'}:null;
    const preserveAirframesTarget=!nextTarget&&planeFinderRegistration?.provider==='airframes';
    const targetChanged = !preserveAirframesTarget&&(planeFinderRegistration?.icao !== nextTarget?.icao ||
      planeFinderRegistration?.registration !== nextTarget?.registration ||
      planeFinderRegistration?.provider !== nextTarget?.provider);
    if(targetChanged)clearPlaneFinderPhoto();
    const explicitEncounter=selectionIdentity?.explicit===true&&selectionIdentity.icao===selected&&!encounterChanged(selectionIdentity,row);
    const lookupAllowed = explicitEncounter&&!connectionFailed && input !== 'iq-file' && input !== 'practice' && input !== 'flarm' &&
      row.source !== 'fr24-api' && row.source !== 'practice' && row.source !== 'radarcape-http' && snapshot?.source !== 'practice';
    if(!lookupAllowed)invalidatePhotoLookup(input==='iq-file'
      ?'Recorded playback is excluded from public photo lookups.'
      :connectionFailed?'Photo lookup paused while the receiver is disconnected.'
      :'Public photo lookup requires live local aircraft data.');
    if(!preserveAirframesTarget)planeFinderRegistration=lookupAllowed?nextTarget:null;
    planeFinderPhotoButton.textContent='Try public photos again';
    planeFinderPageLink.hidden=!registration||Boolean(airframesRegistration);
    planeFinderPageLink.href=registration?'https://planefinder.net/data/aircraft/'+encodeURIComponent(registration):'#';
    planeFinderSection.hidden=!populated;
    renderPlaneFinderPhotos();
    if(nextTarget&&lookupAllowed&&typeof lookupPhotos==='function'&&
        photoAttemptedTarget!==nextTarget.icao+'|'+nextTarget.registration+'|'+nextTarget.provider){
      photoAttemptedTarget=nextTarget.icao+'|'+nextTarget.registration+'|'+nextTarget.provider;
      requestPlaneFinderPhoto();
    }
  }
  function validRegistration(value){
    if(typeof value!=='string')return '';
    const registration=value.replace(/[\s\u0000-\u001f]+/g,'').toUpperCase();
    return /^[A-Z0-9-]{1,16}$/.test(registration)?registration:'';
  }
  function freshPlaneFinderMetadata(metadata){
    const now=Date.now()/1000;
    if(Number.isFinite(metadata.expires_at))return now<metadata.expires_at;
    return Number.isFinite(metadata.received_at)&&now-metadata.received_at>=0&&now-metadata.received_at<=21600;
  }
  async function requestPlaneFinderPhoto(){
    if(!planeFinderRegistration||typeof lookupPhotos!=='function'||photoRequest||lost||selectionIdentity?.explicit!==true||selectionIdentity.icao!==selected||encounterChanged(selectionIdentity,snapshot)||
        connectionFailed||input==='iq-file'||input==='practice'||input==='flarm'||
        ['fr24-api','practice','radarcape-http'].includes(snapshot?.source))return;
    const target={...planeFinderRegistration},requestGeneration=generation;
    const controller=typeof AbortController==='function'?new AbortController():null;
    const request={...target,generation:requestGeneration,controller};
    photoRequest=request;
    photoResult=null;photoError='';planeFinderPhotoButton.disabled=true;
    planeFinderPhotoStatus.textContent='Looking for public photos…';planeFinderPhotoList.replaceChildren();
    try{
      const result=await lookupPhotos(target.icao,target.registration,target.provider,{signal:controller?.signal});
      if(photoRequest!==request||generation!==requestGeneration||selected!==target.icao||selectionIdentity?.explicit!==true||encounterChanged(selectionIdentity,snapshot)||
          !planeFinderRegistration||planeFinderRegistration.registration!==target.registration||planeFinderRegistration.provider!==target.provider)return;
      if(result?.state==='error'){
        photoError=String(result.message||'Photo lookup failed.').replace(/[\s\u0000-\u001f]+/g,' ').slice(0,240);
        photoResult=null;
      }else{
      photoResult={...target,photos:Array.isArray(result?.photos)?result.photos.slice(0,4):[]};
      photoError='';
      }
    }catch(error){
      if(photoRequest!==request||generation!==requestGeneration||selected!==target.icao||selectionIdentity?.explicit!==true||encounterChanged(selectionIdentity,snapshot)||
          !planeFinderRegistration||planeFinderRegistration.registration!==target.registration||planeFinderRegistration.provider!==target.provider)return;
      photoError=String(error?.message||'Photo lookup failed.').replace(/[\s\u0000-\u001f]+/g,' ').slice(0,240);
    }finally{
      if(photoRequest===request&&selected===target.icao&&generation===requestGeneration){
        photoRequest=null;planeFinderPhotoButton.disabled=false;renderPlaneFinderPhotos();
      }
    }
  }
  function safePhotoUrl(value,hosts){
    try{const url=new URL(value);return url.protocol==='https:'&&hosts.includes(url.hostname.toLowerCase())?url.href:'';}catch(_error){return '';}
  }
  function renderPlaneFinderPhotos(){
    if(!planeFinderPhotoStatus||!planeFinderPhotoList)return;
    const retryAvailable=!!planeFinderRegistration&&typeof lookupPhotos==='function'&&
      !photoRequest&&(!!photoError||!!photoResult&&photoResult.photos.length===0);
    planeFinderPhotoButton.hidden=!retryAvailable;
    planeFinderPhotoButton.disabled=!!photoRequest;
    if(photoRequest===renderedPhotoRequest&&photoResult===renderedPhotoResult&&photoError===renderedPhotoError)return;
    renderedPhotoRequest=photoRequest;renderedPhotoResult=photoResult;renderedPhotoError=photoError;
    planeFinderPhotoList.replaceChildren();
    if(photoRequest){planeFinderPhotoStatus.textContent='Looking for public photos…';return;}
    if(photoError){planeFinderPhotoStatus.textContent=photoError;return;}
    if(!photoResult){planeFinderPhotoStatus.textContent='';return;}
    const photos=photoResult.photos;
    if(!photos.length){planeFinderPhotoStatus.textContent='No public photos were found for this registration.';return;}
    planeFinderPhotoStatus.textContent=photos.length+' public photo'+(photos.length===1?'':'s')+'. Photographer credits and licence links are below each image.';
    for(const photo of photos){
      if(!photo||typeof photo!=='object')continue;
      const src=typeof photo.image_data_url==='string'&&/^data:image\/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/.test(photo.image_data_url)&&photo.image_data_url.length<=3500000
        ?photo.image_data_url:'';
      const page=safePhotoUrl(photo.photo_url||photo.file_page_url,['commons.wikimedia.org','www.simpictures.com']);
      if(!src||!page)continue;
      const card=element('figure');card.className='aircraft-photo';
      const link=element('a');link.href=page;link.target='_blank';link.rel='noopener noreferrer';link.setAttribute('aria-label','Open photo source page');
      const image=element('img');image.src=src;image.alt=String(photo.title||'Aircraft photograph').slice(0,180);image.loading='lazy';image.decoding='async';image.referrerPolicy='no-referrer';link.append(image);card.append(link);
      const caption=element('figcaption');
      const attribution=element('span');attribution.textContent=String(photo.attribution||('Photo by '+String(photo.author||'Photographer')+' · '+String(photo.license_name||'Licence'))).slice(0,400);caption.append(attribution);
      const sources=element('span');sources.className='aircraft-photo-links';
      const sourceLink=element('a');sourceLink.href=page;sourceLink.target='_blank';sourceLink.rel='noopener noreferrer';sourceLink.textContent=String(photo.source||'Photo source').slice(0,80);sources.append(sourceLink);
      const author=safePhotoUrl(photo.author_url,['commons.wikimedia.org','www.simpictures.com']);
      if(author){const separator=textNode(' · '),authorLink=element('a');authorLink.href=author;authorLink.target='_blank';authorLink.rel='noopener noreferrer';authorLink.textContent=String(photo.author||'Photographer').slice(0,100);sources.append(separator,authorLink);}
      const license=safePhotoUrl(photo.license_url,['creativecommons.org','commons.wikimedia.org','www.simpictures.com']);
      if(license){const separator=textNode(' · '),licenseLink=element('a');licenseLink.href=license;licenseLink.target='_blank';licenseLink.rel='noopener noreferrer';licenseLink.textContent=String(photo.license_name||'Licence').slice(0,80);sources.append(separator,licenseLink);}
      caption.append(element('br'),sources);card.append(caption);planeFinderPhotoList.append(card);
    }
  }
  function clearPlaneFinderPhoto(){
    photoRequest?.controller?.abort();photoRequest=null;photoResult=null;photoError='';planeFinderRegistration=null;photoAttemptedTarget=null;
    if(planeFinderPhotoButton)planeFinderPhotoButton.disabled=false;
    if(planeFinderPhotoList)planeFinderPhotoList.replaceChildren();
    if(planeFinderPhotoStatus)planeFinderPhotoStatus.textContent='';
  }
  function invalidatePhotoLookup(message){
    photoRequest?.controller?.abort();photoRequest=null;photoResult=null;photoError='';photoAttemptedTarget=null;
    renderedPhotoRequest=renderedPhotoResult=renderedPhotoError=undefined;
    if(planeFinderPhotoButton){planeFinderPhotoButton.hidden=true;planeFinderPhotoButton.disabled=false;}
    if(planeFinderPhotoList)planeFinderPhotoList.replaceChildren();
    if(planeFinderPhotoStatus)planeFinderPhotoStatus.textContent=message||'';
  }
  function drawHistory(){
    if(!selected)return;
    drawChart('altitude-history',[['altitude_baro','Barometric','#08776a'],['altitude_gnss','GNSS','#9f5bca'],['altitude','Unspecified','#647b8d']], 'ft');
    drawChart('speed-history',[['groundspeed','Ground','#08776a'],['indicated_airspeed','Indicated','#bf731d'],['true_airspeed','True','#526cc5']], 'kt');
  }
  function drawChart(id,series,unit){
    const svg=byId(id),ns='http://www.w3.org/2000/svg',width=340,height=135,left=46,right=9,top=12,bottom=25;
    svg.replaceChildren();svg.setAttribute('viewBox',`0 0 ${width} ${height}`);
    svg.setAttribute('role','group');
    const chartLabel=(svg.getAttribute('aria-label')||'Received aircraft history').replace(/\. Focus a plotted sample.*$/,'');
    svg.setAttribute('aria-label',chartLabel+'. Focus a plotted sample and use Left and Right Arrow to inspect real received samples in time order.');
    const now=Date.now()/1000,start=now-600;
    const samples=history.filter(sample=>Number.isFinite(sample.time)&&sample.time>=start-2&&sample.time<=now+2);
    const all=series.flatMap(([key])=>samples.filter(sample=>Number.isFinite(sample[key])&&(key!=='altitude'||(!Number.isFinite(sample.altitude_baro)&&!Number.isFinite(sample.altitude_gnss)))).map(sample=>sample[key]));
    const append=(tag,attrs,text)=>{const node=ownerDocument().createElementNS(ns,tag);for(const [key,value] of Object.entries(attrs))node.setAttribute(key,value);if(text!==undefined)node.textContent=text;svg.append(node);return node;};
    if(!all.length){append('text',{x:width/2,y:height/2,'text-anchor':'middle',class:'chart-empty'},'Waiting for received '+(unit==='ft'?'altitude':'speed')+' samples');byId(id+'-legend').textContent='No samples yet';return;}
    let min=Math.min(...all),max=Math.max(...all);if(min===max){const margin=Math.abs(min)>=100?100:10;min-=margin;max+=margin;}
    const rawStep=(max-min)/3,magnitude=10**Math.floor(Math.log10(rawStep)),fraction=rawStep/magnitude;
    const step=magnitude*(fraction<=1?1:fraction<=2?2:fraction<=5?5:10);
    min=Math.floor(min/step)*step;max=Math.ceil(max/step)*step;
    const ticks=Array.from({length:Math.round((max-min)/step)+1},(_,index)=>min+index*step);
    const x=time=>left+(time-start)/600*(width-left-right),y=value=>top+(max-value)/(max-min)*(height-top-bottom);
    for(const value of ticks){append('line',{x1:left,y1:y(value),x2:width-right,y2:y(value),class:'chart-grid'});append('text',{x:left-5,y:y(value)+3,'text-anchor':'end',class:'chart-axis'},number(value));}
    append('text',{x:left,y:height-5,class:'chart-axis'},'10 min ago');append('text',{x:(left+width-right)/2,y:height-5,'text-anchor':'middle',class:'chart-axis'},'5 min');append('text',{x:width-right,y:height-5,'text-anchor':'end',class:'chart-axis'},'Now');
    const active=[],renderedPoints=[];
    const utcTimestamp=time=>{
      const micros=Math.round(time*1e6),seconds=Math.floor(micros/1e6),fraction=micros-seconds*1e6;
      return new Date(seconds*1000).toISOString().replace('.000Z','')+'.'+String(fraction).padStart(6,'0')+'Z';
    };
    for(const [key,label,color] of series){
      const points=samples.filter(sample=>Number.isFinite(sample[key])&&(key!=='altitude'||(!Number.isFinite(sample.altitude_baro)&&!Number.isFinite(sample.altitude_gnss)))).map(sample=>({time:sample.field_times?.[key]??sample.time,value:sample[key]})).filter(sample=>sample.time>=start&&sample.time<=now+2);
      if(!points.length)continue;active.push(label+' ('+unit+')');
      let path='',previous=null;
      for(const sample of points){
        path+=(previous&&sample.time-previous.time<=30?' L':' M')+x(sample.time).toFixed(1)+' '+y(sample.value).toFixed(1);
        const moment=utcTimestamp(sample.time);
        const description=`${label}: ${String(sample.value)} ${unit} at ${moment}`;
        const point=append('circle',{cx:x(sample.time),cy:y(sample.value),r:2.4,fill:color,tabindex:'-1',role:'button','aria-label':description,'aria-pressed':'false',class:'chart-point'});
        point.append(ownerDocument().createElementNS(ns,'title'));
        point.lastChild.textContent=description;
        renderedPoints.push({node:point,time:sample.time,label,value:sample.value,color,description});
        previous=sample;
      }
      append('path',{d:path,fill:'none',stroke:color,'stroke-width':1.8});
    }
    byId(id+'-legend').textContent=active.join(' · ');
    renderedPoints.sort((a,b)=>a.time-b.time||a.label.localeCompare(b.label));
    const inspect=index=>{
      const point=renderedPoints[index];
      renderedPoints.forEach((item,itemIndex)=>{
        item.node.setAttribute('tabindex',itemIndex===index?'0':'-1');
        item.node.setAttribute('aria-pressed',itemIndex===index?'true':'false');
        item.node.setAttribute('r',itemIndex===index?'4':'2.4');
      });
      byId(id+'-legend').textContent=active.join(' · ')+' · '+point.description;
    };
    renderedPoints.forEach((point,index)=>{
      point.node.addEventListener('focus',()=>inspect(index));
      point.node.addEventListener('pointerover',()=>inspect(index));
      point.node.addEventListener('keydown',event=>{
        if(event.key!=='ArrowLeft'&&event.key!=='ArrowRight')return;
        event.preventDefault();
        const next=(index+(event.key==='ArrowLeft'?-1:1)+renderedPoints.length)%renderedPoints.length;
        renderedPoints[next].node.focus();
      });
    });
    if(renderedPoints.length)renderedPoints[renderedPoints.length-1].node.setAttribute('tabindex','0');
  }
  function updateFlarm(tracks){
    if(!selected.startsWith('FLARM:'))return;
    const track=(Array.isArray(tracks)?tracks:[]).find(item=>'FLARM:'+String(item.id||'')===selected&&Number.isFinite(item.expires_at)&&item.expires_at>Date.now()/1000);
    if(!track){closePanel(false);return;}
    flarmTrack=track;lost=false;selectFlarm(track);
  }
  return {init,select,selectFlarm,updateFlarm,update,refresh,connectionError,close:closePanel,inspectApiResult,root:()=>panelRoot};
})();


