'use strict';
const $=id=>document.getElementById(id);
let token=location.hash.slice(1);
try {
  if (token) sessionStorage.setItem('frw-token',token);
  else token=sessionStorage.getItem('frw-token')||'';
} catch {}
if(location.hash)history.replaceState(null,'',location.pathname+location.search);
const workspaceQuery=new URLSearchParams(location.search);
const detachedWorkspace=workspaceQuery.get('workspace')||'';
const detachedPopup=Boolean(detachedWorkspace&&workspaceQuery.has('owner')&&window.opener&&!window.opener.closed);
let config=null,status=null,planefinderSettings=null,flarmSettings=null,page='overview',selected='',stopped=false,importPreview='',signupRunning=false,statusPollError=null,lastLogsText='',planefinderDirty=false,planefinderRegistering=false,planefinderRegistrationUncertain=false,planefinderRevision=0,flarmDirty=false;
const fieldNames={};
let aircraftSortKey='';
let aircraftSortReverse=false;
let aircraftKeyLoaded=false,aircraftKeyLoading=false;
const descriptors={
 'receiver-fields':[
  ['receiver','Input type','select',[['usb','USB RTL-SDR · 1090 MHz'],['beast-tcp','Beast TCP'],['avr-tcp','AVR TCP'],['sbs-tcp','SBS TCP (decoded reports)'],['sbs-serial','SBS serial · USB virtual COM'],['beast-serial','Beast serial / COM'],['avr-serial','AVR serial / COM'],['radarcape-http','Radarcape HTTP snapshot · display only'],['iq-file','Recorded I/Q file (local playback)']]],
  ['device','USB decoder index','text',null,'0 is the first compatible receiver, 1 is the second.'],['host','Input host','text',null,'For Radarcape, use its LAN address or its USB network gadget connection.'],['input_port','Input TCP port / Radarcape HTTP port','number',null,'Radarcape HTTP uses port 80 by default. Its snapshot is display-only and cannot be shared as raw receiver data.'],['serial_port','Windows serial port','text'],['baudrate','Serial baud rate','select',[9600,19200,38400,57600,115200,230400,460800,921600,1000000,1500000,2000000,3000000]],['iq_file','Full path to .uc8 recording','text',null,'Playback stays local; uploading is disabled.'],['sample_rate','Sample rate','select',[[2400000,'2.4 MHz'],[2000000,'2.0 MHz']]]
 ],
 'tuning-fields':[['gain','Tuner gain (dB)','number',null,'−10 = automatic. 0–60 = manual gain.'],['bandwidth_khz','Tuner bandwidth (kHz)','number',null,'0 uses the driver default; otherwise choose 300–3200 kHz.'],['ppm','Frequency correction (PPM)','number'],['error_correction','Bit error correction','select',[[0,'Off'],[1,'1 bit'],[2,'Up to 2 bits']]],['agc','Digital automatic gain','checkbox'],['bias_tee','Bias tee power','checkbox'],['dc_filter','DC filter','checkbox'],['phase_enhance','Phase enhancement','checkbox'],['mode_ac','Decode anonymous Mode A/C replies','checkbox'],['meteo','Try identifying Comm-B weather reports','checkbox'],['capture_mb','Local message archive (MiB)','number',null,'0 disables recording (0–4096 MiB).']],
 'location-fields':[['latitude','Latitude (decimal degrees)','number',null,'South is negative. Optional for local reception.'],['longitude','Longitude (decimal degrees)','number',null,'West is negative.'],['altitude_ft','Antenna altitude AMSL (feet)','number',null,'Copy this value into official registration.'],['range_nm','Maximum position range (NM)','number']],
 'sharing-fields':[['feed_enabled','Upload live reception to Flightradar24','checkbox'],['mlat','Request MLAT with timestamped input','checkbox'],['mlat_without_gps','Allow MLAT without a GPS receiver','checkbox']],
 'output-fields':[['raw','Enable RAW / AVR output','checkbox'],['raw_port','RAW port','number'],['bs','Enable BaseStation / SBS output','checkbox'],['bs_port','SBS port','number'],['beast','Enable Beast output','checkbox'],['beast_port','Beast port','number'],['bind_interface','Data stream access','select',[['127.0.0.1','This PC only'],['0.0.0.0','Local network (all interfaces)']]]],
 'contributor-fields':[['contributor_enabled','Share live Beast data with a feeder','checkbox',null,'Separate live output for a FlightAware PiAware or OpenSky Network feeder. This does not change Flightradar24 sharing. Live USB, Beast and timestamped AVR input can be shared.'],['contributor_bind','Feeder connection access','select',[['127.0.0.1','This PC only'],['0.0.0.0','Local network (all interfaces)']]],['contributor_port','Feeder Beast port','number',null,'Default port 31005. Use 127.0.0.1 for a feeder on this PC, or this PC’s LAN IP address for another computer.']],
 'operation-fields':[['global_timeout','Reconnect after no frames (seconds)','number',null,'0 disables the inactivity timeout.'],['aircraft_ttl','Remove stale aircraft after (seconds)','number'],['logmode','Diagnostic file logging','select',[[0,'No file log'],[1,'On'],[2,'On · default']]],['autostart_receiver','Start receiver when this app opens','checkbox']]
};
const nullable=new Set(['latitude','longitude','altitude_ft']);
function showNotice(message,error=false){statusPollError=null;const active=error?$('error'):$('notice');$(error?'notice':'error').hidden=true;active.textContent=message;active.hidden=false;}
async function api(path, data, requestOptions = {}) {
  const options = {headers: {Authorization: 'Bearer ' + token}, signal: requestOptions.signal};
  if (data !== undefined) {
    options.method = 'POST';
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(data);
  } else if (!options.signal && typeof AbortSignal !== 'undefined' && AbortSignal.timeout) {
    options.signal = AbortSignal.timeout(path === 'status' ? 8000 : 15000);
  }
  const response = await fetch('/api/' + path, options);
  const value = await response.json();
  if (!response.ok) {
    const error = new Error(value.error || `Request failed (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return value;
}
async function action(fn,button){if(button)button.disabled=true;try{await fn();$('error').hidden=true;}catch(e){showNotice(e.message,true);}finally{if(button){button.disabled=false;if(button.id.startsWith('flarm-'))renderFlarm(flarmSettings);}if(button&&button.id==='planefinder-register')renderPlaneFinder();}}
function buildFields(){for(const [target,fields] of Object.entries(descriptors)){const root=$(target);root.className='form-fields';fieldNames[target]=[];for(const [key,label,type,choices,hint] of fields){fieldNames[target].push(key);const wrap=document.createElement('div');if(type==='checkbox'||type==='text')wrap.className='wide';wrap.dataset.field=key;const lab=document.createElement('label');lab.htmlFor='setting-'+key;lab.textContent=label;const input=document.createElement(type==='select'?'select':'input');input.id='setting-'+key;input.name=key;if(type!=='select')input.type=type;if(type==='number')input.step=['gain','latitude','longitude','range_nm','altitude_ft'].includes(key)?'any':'1';if(type==='select'){for(const choice of choices){const [value,name]=Array.isArray(choice)?choice:[choice,choice];input.add(new Option(name,value));}}if(type==='checkbox'){lab.className='check';lab.prepend(input);wrap.append(lab);}else wrap.append(lab,input);if(hint){const p=document.createElement('div');p.className='field-hint';p.id='hint-'+key;p.textContent=hint;input.setAttribute('aria-describedby',p.id);wrap.append(p);}root.append(wrap);}}$('setting-receiver').addEventListener('change',inputVisibility);}
let displayedReceiver='';
function inputVisibility(){const receiver=$('setting-receiver').value;if(displayedReceiver&&receiver!==displayedReceiver&&receiver==='radarcape-http'&&Number($('setting-input_port').value)===30005)$('setting-input_port').value=80;displayedReceiver=receiver;const native=['usb','iq-file'].includes(receiver),sbs=['sbs-tcp','sbs-serial'].includes(receiver),radarcape=receiver==='radarcape-http';const rules={device:receiver==='usb',host:receiver.endsWith('tcp')||radarcape,input_port:receiver.endsWith('tcp')||radarcape,serial_port:receiver.endsWith('serial'),baudrate:receiver.endsWith('serial'),iq_file:receiver==='iq-file',sample_rate:native,gain:receiver==='usb',bandwidth_khz:receiver==='usb',ppm:receiver==='usb',agc:receiver==='usb',bias_tee:receiver==='usb',error_correction:native,dc_filter:native,phase_enhance:native,mode_ac:native,meteo:!sbs&&!radarcape};for(const [k,v]of Object.entries(rules))document.querySelector(`[data-field="${k}"]`).hidden=!v;for(const key of ['feed_enabled','raw','bs','beast','contributor_enabled']){const input=$('setting-'+key);input.disabled=radarcape;input.title=radarcape?'Unavailable for Radarcape display-only snapshots. The saved setting is preserved.':'';}const sharingIntro=document.querySelector('#page-sharing .intro p');if(radarcape){sharingIntro.textContent='Radarcape HTTP provides a read-only aircraft snapshot over LAN or its USB network gadget. It does not provide raw receiver data. Upload and output settings are paused for this input and resume unchanged when you select a compatible receiver.';}else{sharingIntro.textContent='The Windows receiver passes live data to the unchanged official feeder, which connects to Flightradar24 using its own upload protocol.';}}
function populate(){for(const fields of Object.values(descriptors)){for(const [key,,type] of fields){const node=$('setting-'+key);if(type==='checkbox')node.checked=config[key];else node.value=config[key]??'';}}$('key-status').textContent=config.has_key?'A sharing key is stored for this Windows user.':'No sharing key is stored yet.';displayedReceiver=config.receiver;inputVisibility();}
async function loadSettings(){config=await api('settings');populate();}
function receiverLocation(){return config&&config.latitude!=null&&config.longitude!=null?`${Number(config.latitude).toFixed(5)}, ${Number(config.longitude).toFixed(5)}`:null;}
let planefinderSaving=false;
function mergePlaneFinderStatus(polled,revisionAtStart){
 if(!polled)return polled;
 if(revisionAtStart===planefinderRevision&&!planefinderSaving&&!planefinderRegistering){
  planefinderSettings={...planefinderSettings,...polled};
  return polled;
 }
 if(!planefinderSettings)return polled;
 return {...polled,
  enabled:planefinderSettings.enabled,
  receive_metadata:planefinderSettings.receive_metadata,
  has_share_code:planefinderSettings.has_share_code,
  has_recovery_code:planefinderSettings.has_recovery_code,
  code_unreadable:planefinderSettings.code_unreadable,
 };
}
function renderPlaneFinder(live=status&&status.planefinder){
 if(!config)return;
 const location=receiverLocation();
 $('planefinder-location').textContent=location?`Saved antenna location ${location}. This location is sent with receiver setup and sharing.`:'Set and save your antenna latitude and longitude in Receiver before enabling Plane Finder sharing.';
 if(!planefinderDirty){$('planefinder-enabled').checked=!!(planefinderSettings&&planefinderSettings.enabled);$('planefinder-metadata').checked=!!(planefinderSettings&&planefinderSettings.receive_metadata);}
 const hasCode=planefinderSettings?!!planefinderSettings.has_share_code:!!(live&&live.has_share_code);
 const hasRecovery=planefinderSettings?!!planefinderSettings.has_recovery_code:!!(live&&live.has_recovery_code);
 if(hasCode&&/needs to be saved manually|copy the receiver code below/i.test($('planefinder-register-status').textContent))$('planefinder-register-status').textContent='Receiver code saved securely. Open your Plane Finder receiver account to link it.';
 if(planefinderRegistrationUncertain&&hasCode)$('planefinder-register-status').textContent='Receiver code created and stored securely. Open your Plane Finder receiver account to link this code.';
 if(hasRecovery&&planefinderSettings?.registration_warning)$('planefinder-register-status').textContent=planefinderSettings.registration_warning;
 else if(planefinderRegistrationUncertain&&hasRecovery)$('planefinder-register-status').textContent='Copy the receiver code below, paste it into the receiver share code field and save.';
 if(hasCode||hasRecovery)planefinderRegistrationUncertain=false;
 $('planefinder-code-status').textContent=hasCode?'A share code is stored securely for this Windows user. It is never shown in settings.':hasRecovery?'The new receiver code still needs to be saved. Copy it below, paste it into the receiver share code field and save.':'No Plane Finder share code is stored yet.';
 $('planefinder-created-code').hidden=!hasCode&&!hasRecovery;
 $('planefinder-created-code-guidance').textContent=hasRecovery?'The receiver code has not been saved securely. Copy it, paste it into the receiver share code field, then save Plane Finder settings. You can also disconnect to discard it.':'A receiver code has been stored securely for this Windows user. Use the receiver account page above to link it to your account.';
 const unreadable=!!planefinderSettings?.code_unreadable;
 if(unreadable)$('planefinder-code-status').textContent='The stored receiver code could not be opened for this Windows user. Enter the code again and save it.';
 $('planefinder-disconnect').disabled=planefinderSaving||(!hasCode&&!hasRecovery&&!unreadable&&!planefinderSettings?.enabled);
 $('planefinder-register').disabled=planefinderRegistering||planefinderSaving||hasCode||hasRecovery||unreadable||!location;
 const state=live||{};
 let message=state.message|| (state.state&&state.state!=='stopped'?`Plane Finder ${state.state}.`:'Plane Finder is off.');
 const counts=[];
 if(Number.isFinite(Number(state.queued))&&Number(state.queued)>0)counts.push(`${Number(state.queued)} queued`);
 if(Number.isFinite(Number(state.sent))&&Number(state.sent)>0)counts.push(`${Number(state.sent)} sent`);
 if(state.last_sent_at)counts.push(`last sent ${new Date(Number(state.last_sent_at)*1000).toLocaleString()}`);
 if(state.last_metadata_at)counts.push(`aircraft details received ${new Date(Number(state.last_metadata_at)*1000).toLocaleString()}`);
 if(Number(state.metadata_count)>0)counts.push(`${Number(state.metadata_count)} aircraft with details`);
 $('planefinder-status').textContent=counts.length?`${message} ${counts.join(' · ')}`:message;
 const mlatStatus=state.mlat_status||'unknown';
 const mlatMessage=state.mlat_message||(mlatStatus==='disabled'?'Plane Finder sharing is disabled.':mlatStatus==='unsupported_receiver'?'This sender cannot provide the timing data required for Plane Finder MLAT.':'Plane Finder MLAT status is not available.');
 $('planefinder-mlat-status').textContent=`Plane Finder MLAT (${mlatStatus}): ${mlatMessage}`;
 const canShare=!!location&&!hasRecovery&&(hasCode||$('planefinder-share-code').value.trim().length>0);
 $('planefinder-enabled').disabled=!canShare&&!$('planefinder-enabled').checked;
 $('planefinder-save-code').disabled=planefinderSaving||planefinderRegistering||!$('planefinder-share-code').value.trim();
 $('planefinder-save').disabled=planefinderSaving||planefinderRegistering;
}
async function loadPlaneFinder(){const revision=planefinderRevision;const settings=await api('planefinder');if(revision!==planefinderRevision)return planefinderSettings;planefinderSettings=settings;if(planefinderSettings.has_share_code||planefinderSettings.has_recovery_code)planefinderRegistrationUncertain=false;renderPlaneFinder();return planefinderSettings;}
function flarmSerial(device){const explicit=String(device?.serial||'').trim();if(explicit)return explicit;const match=String(device?.InstanceId||'').match(/(?:^|\b)Serial:\s*(.+)$/i);return match?match[1].trim():'';}
function renderFlarm(value){if(!value)return;const selector=$('flarm-device'),saved=String(value.device_key||value.device_serial||''),enabled=$('flarm-enabled'),supported=value.supported===true,scanAllowed=value.scan_allowed!==false;if(!flarmDirty){enabled.checked=!!value.enabled;if(saved&&selector.value!==saved){let option=[...selector.options].find(item=>item.value===saved);if(!option){option=new Option(`Saved tuner ${value.device_serial||saved} (scan to verify)`,saved);option.dataset.deviceIndex=value.device_index??'';option.dataset.deviceSerial=value.device_serial||'';option.dataset.deviceKey=value.device_key||'';selector.add(option);}selector.value=saved;}}enabled.disabled=!supported&&!value.enabled;$('flarm-scan').disabled=!supported||!scanAllowed;$('flarm-save').disabled=!supported&&!value.enabled;const range=Array.isArray(value.frequency_band_mhz)?`${value.frequency_band_mhz[0]}–${value.frequency_band_mhz[1]} MHz`:null;const state=(!supported||!scanAllowed)?value.support_message||value.message||value.state||'FLARM reception is unavailable.':value.message||value.state||'FLARM reception is off.';const frames=Number(value.frames),tracks=Number(value.tracks_count);const counts=[];if(Number.isFinite(frames))counts.push(`${frames} messages received`);if(Number.isFinite(tracks))counts.push(`${tracks} nearby aircraft`);$('flarm-status').textContent=[state,range?`${value.region||'Australia'} channel centres ${range}`:'',counts.join(' · '),value.error||''].filter(Boolean).join(' · ');if(!scanAllowed)$('flarm-device-help').textContent=value.support_message||'Scanning is unavailable while the primary USB receiver is running on this platform.';else if(!supported)$('flarm-device-help').textContent=value.support_message||'Secondary FLARM reception is not supported on this platform.';}
async function loadFlarm(){flarmSettings=await api('flarm');renderFlarm(flarmSettings);}
async function scanFlarmDevices(){if(flarmSettings?.supported!==true)throw new Error(flarmSettings?.support_message||'Secondary FLARM reception is unavailable on this platform.');if(flarmSettings?.scan_allowed===false)throw new Error(flarmSettings.support_message||'Scanning is unavailable while the primary USB receiver is running.');const value=await api('flarm/devices'),selector=$('flarm-device'),saved=String(flarmSettings?.device_key||flarmSettings?.device_serial||selector.value||''),legacySerial=flarmSettings?.device_key?'':String(flarmSettings?.device_serial||'');if(value.supported===false||value.scan_allowed===false)throw new Error(value.support_message||value.error||'Secondary tuner scanning is unavailable right now.');selector.replaceChildren(new Option('Choose a second tuner',''));let found=0,resolvedSaved='';const identities=new Set();for(const device of value.devices||[]){const serial=flarmSerial(device),device_key=String(device.device_key||''),identity=device_key||serial;if(!identity||identities.has(identity))continue;identities.add(identity);const name=device.FriendlyName||device.Status||'USB receiver',detail=serial?`serial ${serial}`:'serial unavailable · stable USB identity';const option=new Option(`${name} · ${detail}`,identity);option.dataset.deviceIndex=device.index??'';option.dataset.deviceKey=device_key;option.dataset.deviceSerial=serial;selector.add(option);if(identity===saved||(legacySerial&&serial===legacySerial))resolvedSaved=identity;found++;}if(saved&&!resolvedSaved&&!([...selector.options].some(option=>option.value===saved))){const option=new Option(`Saved tuner ${flarmSettings?.device_serial||saved} (scan to verify)`,saved);option.dataset.deviceIndex=flarmSettings?.device_index??'';option.dataset.deviceKey=flarmSettings?.device_key||'';option.dataset.deviceSerial=flarmSettings?.device_serial||'';selector.add(option);}if(saved)selector.value=resolvedSaved||saved;$('flarm-device-help').textContent=value.error|| (found?'Select the second tuner, then save.':saved?'Saved tuner is not currently detected. Connect it and scan again.':'No second tuner with a stable device identity was found. Connect a supported USB receiver and scan again.');}
async function saveFlarm(){const enabled=$('flarm-enabled').checked;if(enabled&&flarmSettings?.supported!==true)throw new Error(flarmSettings?.support_message||'Secondary FLARM reception is unavailable on this platform.');if(enabled&&flarmSettings?.scan_allowed===false)throw new Error(flarmSettings.support_message||'Stop the primary receiver before scanning on this platform.');const selected=$('flarm-device').selectedOptions[0],identity=$('flarm-device').value||String(flarmSettings?.device_key||flarmSettings?.device_serial||''),device_key=selected?.dataset.deviceKey||String(flarmSettings?.device_key||''),device_serial=selected?.dataset.deviceSerial||(identity&&!device_key?identity:String(flarmSettings?.device_serial||'')),device_index=selected?.dataset.deviceIndex||flarmSettings?.device_index||'';if(enabled&&(!identity||device_index===''))throw new Error('Scan and select a currently detected second tuner before enabling FLARM reception.');if(enabled){const devices=await api('flarm/devices');const match=(devices.devices||[]).filter(item=>(device_key?String(item.device_key||'')===device_key:flarmSerial(item)===device_serial)&&String(item.index)===String(device_index));if(match.length!==1)throw new Error('The selected secondary tuner is no longer available. Scan again and reselect it.');}flarmSettings=await api('flarm',{enabled,device_key,device_serial,device_index});flarmDirty=false;renderFlarm(flarmSettings);showNotice(flarmSettings.enabled?'Secondary FLARM receiver settings saved.':'FLARM reception is off.');}
async function save(groups){const next={...config};delete next.has_key;delete next.key_storage;for(const group of groups)for(const [key,,type]of descriptors[group]){const input=$('setting-'+key);next[key]=type==='checkbox'?input.checked:type==='number'?(nullable.has(key)&&input.value===''?null:Number(input.value)):type==='select'&&typeof config[key]==='number'?Number(input.value):input.value;}await api('settings',{settings:next});config={...next,has_key:config.has_key,key_storage:config.key_storage};showNotice('Settings saved. Start the receiver to use them.');}
function navigate(next) {
  const settings = $('station-settings');
  const section = settingsSections.get(next);
  const target = $('page-' + next);
  if (!target || !target.classList.contains('page')) return;
  if (section) {
    settings.querySelectorAll('.page').forEach(node => node.hidden = node !== target);
    for (const button of settingsSections.values()) {
      if (button === section) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    }
    $('settings-select').value = next;
    settings.dataset.section = next;
    $('settings-content').scrollTop = 0;
    if (!settings.open) {
      $('settings-feedback').append($('notice'), $('error'));
      settings.showModal();
    }
    (section.getClientRects().length ? section : $('settings-select')).focus();
  } else {
    if (settings.open) settings.close();
    if (next !== 'overview' && !DetailsWindow.isDetached()) {
      DetailsWindow.dock({focusReturn: false});
      AircraftDetails.close();
    }
    document.querySelectorAll('main > .page').forEach(node => node.hidden = node !== target);
    document.querySelectorAll('.nav[data-page]').forEach(node => {
      const active = node.dataset.page === next;
      node.classList.toggle('active', active);
      if (active) node.setAttribute('aria-current', 'page');
      else node.removeAttribute('aria-current');
    });
    $('page-title').textContent = {overview:'Live reception', 'receiver-views':'Receiver views', logs:'Logs & diagnostics'}[next];
  }
  page = next;
  receiverViews.setActive(page === 'receiver-views');
  airframesViews.setActive(page === 'airframes');
  apiData.setActive(page === 'api-data');
  if (page === 'api-data') apiData.load().catch(error => showNotice(error.message, true));
  if (page === 'receiver-views') receiverViews.update(status, config);
  if (page === 'overview') { renderAircraft(); FrwMap.resize(); }
  if (page === 'logs') refreshPanel('logs', refreshLogs);
  if (page === 'ship-alerts') OmniConsole.loadAlerts();
}
function elapsed(seconds){if(seconds==null)return '—';seconds=Math.max(0,Math.floor(seconds));return seconds>=3600?`${Math.floor(seconds/3600)}h ${Math.floor(seconds%3600/60)}m`:`${Math.floor(seconds/60)}m ${seconds%60}s`;}
function renderContributorStream() {
  const stream = status?.contributor_stream;
  let message = status?.input === 'radarcape-http'
    ? 'Feeder output is paused for Radarcape display-only snapshots.'
    : stream?.message || 'Feeder output is off.';
  if (status?.input !== 'radarcape-http' && stream?.state === 'listening') {
    const host = stream.bind === '127.0.0.1' ? '127.0.0.1' : 'this PC’s LAN address';
    const unit = stream.clients === 1 ? 'connection' : 'connections';
    message = `Listening on ${host}:${stream.port}. ${stream.clients} TCP ${unit}. Check each provider account for recent uploads.`;
  }
  $('contributor-status').textContent = message;
}
function renderPulse(pulse) {
  const panel = $('pulse');
  const counts = pulse?.counts || [];
  const state = pulse?.state || 'unknown';
  if (panel.dataset.state !== state) {
    panel.dataset.state = state;
    $('pulse-label').textContent = pulse?.label || 'Status unavailable';
    $('pulse-feedback').textContent = '';
  }
  $('pulse-source').textContent = pulse?.source || 'Station pulse';
  $('pulse-guidance').textContent = pulse?.guidance || 'The last map view may be out of date. Waiting for an update.';
  $('pulse-track').textContent = pulse ? `${pulse.tracked} aircraft · ${pulse.positioned} located` : 'Last view only';
  const unit = pulse?.mode === 'snapshot' ? 'snapshot' : 'report';
  $('pulse-age').textContent = pulse?.age_seconds == null ? 'No current sample' : `Last ${unit} ${pulse.age_seconds} s ago`;
  $('pulse-copy').disabled = !pulse?.summary;
  $('pulse-figure').hidden = !counts.length;
  const chart = $('pulse-chart');
  const key = JSON.stringify(counts);
  if (key === chart.dataset.samples) return;
  chart.dataset.samples = key;
  chart.replaceChildren();
  const peak = Math.max(1, ...counts);
  const values = counts.map(count => count ?? 'not observed').join(', ');
  chart.setAttribute('aria-label', `Accepted reports in five-second intervals, oldest first: ${values}`);
  $('pulse-total').textContent = `${counts.reduce((sum, count) => sum + (count ?? 0), 0).toLocaleString()} reports`;
  function bar(index, height, colour) {
    const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    const attributes = {x: index * 20, y: 44 - height, width: 16, height, rx: 2, fill: colour};
    for (const [name, value] of Object.entries(attributes)) rect.setAttribute(name, value);
    chart.append(rect);
  }
  counts.forEach((count, index) => {
    bar(index, 44, '#304659');
    if (count !== null) bar(index, Math.max(2, 44 * count / peak), count ? '#70efd1' : '#b5c5d6');
  });
}

function renderStatus(){
 if(!status)return;
 const displayOnly=status.input==='radarcape-http';
 const feeder=status.feeder||{};
 const monitor=displayOnly?{}:(feeder.monitor||{});
 const running=['starting','receiving','reconnecting'].includes(status.state);
 AircraftDetails.update(displayAircraft(),status.input);
 AircraftDetails.updateFlarm(status.flarm?.tracks||[]);
 const pulse = status.reception;
 renderPulse(pulse);
 $('connection').textContent=pulse?.label || status.state;
 $('connection').className='pill '+(pulse?.state==='recent'?'live':['quiet','error','delayed','reconnecting'].includes(pulse?.state)?'problem':'');
 $('start').disabled=running;
 $('stop').disabled=!running;
 $('receiver-state').textContent=status.state;
 $('input-label').textContent=displayOnly?'Radarcape HTTP snapshot':status.input;
 $('metric-aircraft').textContent=displayAircraft().length;
 $('metric-rate').textContent=displayOnly?'—':status.messages_per_second.toLocaleString();
 $('metric-messages').textContent=displayOnly?'—':status.messages.toLocaleString();
 $('metric-uptime').textContent=running?elapsed(Date.now()/1000-status.started):'—';
 $('last-message').textContent=displayOnly?'Radarcape snapshot':status.last_message_age==null?'No messages received':`${status.last_message_age.toFixed(1)} seconds ago`;
 $('feeder-state').textContent=displayOnly?'Paused':feeder.state;
 $('runtime-error').textContent=status.error||(displayOnly?'':feeder.error)||'';
 $('feeder-monitor').textContent=displayOnly?'No feeder status applies to this display-only input.':Object.keys(monitor).length?Object.entries(monitor).map(([k,v])=>`${k} = ${v}`).join('\n'):'No monitor values available. '+feeder.state;
 $('upload-state').textContent=displayOnly?'Unavailable for display-only snapshots':monitor['feed_status']||monitor['feed-status']||'Not confirmed';
 const sentAt=Number(monitor['feed_last_ac_sent_time']),sentCount=Number(monitor['feed_last_ac_sent_num']);
 $('transmission-state').textContent=displayOnly?'Unavailable for display-only snapshots':sentAt>0&&Number.isFinite(sentCount)?`${sentCount} aircraft in last report · ${elapsed(Date.now()/1000-sentAt)} ago`:'No transmission reported';
 $('mlat-state').textContent=displayOnly?'Unavailable for display-only snapshots':monitor['mlat_status']||monitor['mlat-status']||({'YES':'Active','NO':'Not active','NOT-PERMITTED':'Not permitted by service'}[monitor['mlat-ok']])||monitor['mlat_problem']||'Not confirmed';
 renderPlaneFinder();
 renderContributorStream();
 if(page==='overview')renderAircraft();
}
function displayAircraft(){return status?RadarcapeDisplay.merge(status.aircraft,status.radarcape,Date.now()/1000,config?.aircraft_ttl||60):[];}
function aircraftMetadata(row){return row.planefinder&&typeof row.planefinder==='object'?row.planefinder:{};}
function filteredAircraft(){
 if(!status)return [];
 const query=$('search').value.trim().toUpperCase();
 const rows=displayAircraft().filter(row=>{
  const metadata=aircraftMetadata(row);
  const values=[row.icao,row.callsign,row.squawk,metadata.registration,metadata.type];
  return values.some(value=>String(value||'').toUpperCase().includes(query));
 });
 if(aircraftSortKey){
  rows.sort((left,right)=>{
   const leftValue=String(aircraftSortKey==='callsign'?left.callsign||'':
    aircraftSortKey==='squawk'?left.squawk||'':
    aircraftMetadata(left)[aircraftSortKey]||'').trim().toUpperCase();
   const rightValue=String(aircraftSortKey==='callsign'?right.callsign||'':
    aircraftSortKey==='squawk'?right.squawk||'':
    aircraftMetadata(right)[aircraftSortKey]||'').trim().toUpperCase();
   if(!leftValue||!rightValue)return leftValue? -1:rightValue?1:0;
   return (leftValue<rightValue?-1:leftValue>rightValue?1:0)*(aircraftSortReverse?-1:1);
  });
 }
 return rows;
}
function setAircraftSort(key){
 if(aircraftSortKey===key)aircraftSortReverse=!aircraftSortReverse;
 else{aircraftSortKey=key;aircraftSortReverse=false;}
 for(const heading of $('aircraft-table').querySelectorAll('th')){
  const button=heading.querySelector('[data-sort-aircraft]');
  heading.setAttribute('aria-sort',button&&button.dataset.sortAircraft===aircraftSortKey?
   (aircraftSortReverse?'descending':'ascending'):'none');
 }
 renderAircraft();
}
function renderAircraft(){
 const rows=filteredAircraft(),body=$('aircraft-body');
 const focusId=body.contains(document.activeElement)?document.activeElement.dataset.aircraft:null;
 body.replaceChildren();
 if(!status){
  if(focusId)$('search').focus({preventScroll:true});
  $('table-empty').hidden=false;
  $('table-empty').textContent='Receiver unavailable · waiting for an update';
  FrwMap.update([],config,selected,[],true);
  drawRadar();
  return;
 }
 for(const row of rows){
  const metadata=aircraftMetadata(row),tr=document.createElement('tr');
  if(row.icao===selected)tr.className='selected';
  const first=document.createElement('td'),button=document.createElement('button');
  button.className='icao';button.textContent=row.icao;button.dataset.aircraft=row.icao;
  button.setAttribute('aria-label','Highlight aircraft '+row.icao);
  button.addEventListener('click',()=>selectAircraft(row.icao,true,true));
  first.append(button);tr.append(first);
  for(const key of ['callsign','registration','type','altitude','groundspeed','track','squawk','distance_nm','messages','seen']){
   const td=document.createElement('td');
   const value=key==='registration'?metadata.registration:key==='type'?metadata.type:row[key];
   if(key==='type'){
    const type=document.createElement('span');
    type.textContent=value==null||value===''?'—':value;td.append(type);
    const role=FrwMap.getVisual(row,false).role;
    if(role){const tag=document.createElement('span');tag.className='aircraft-table-role-tag';tag.textContent=role.tag;tag.title=role.label+' · '+role.description;td.append(tag);}
   }else td.textContent=value==null||value===''?'—':typeof value==='number'?value.toLocaleString(undefined,{maximumFractionDigits:1}):value;
   tr.append(td);
  }
  body.append(tr);
 }
 $('table-empty').hidden=rows.length>0;
 if(status.aircraft.length&&rows.length===0)$('table-empty').textContent='No aircraft match this filter.';
 else $('table-empty').textContent='No aircraft received yet. Reception depends on your antenna, location and nearby traffic.';
 appendFlarmRows(body);
 window.AircraftColumns?.applyRows();
 if(focusId){
  const target=Array.from(body.querySelectorAll('button.icao')).find(button=>button.dataset.aircraft===focusId);
  (target||$('search')).focus({preventScroll:true});
 }
 drawRadar();FrwMap.update(rows,config,selected,status.flarm?.tracks||[]);
}
async function loadAircraftKey(){
 if(aircraftKeyLoaded||aircraftKeyLoading)return;
 aircraftKeyLoading=true;
 try{
  const key=await api('aircraft-key');
  FrwMap.setKey(key);aircraftKeyLoaded=true;renderAircraft();
 }catch{
  FrwMap.setKey(null);
 }finally{aircraftKeyLoading=false;}
}
function selectAircraft(icao,focus=false,userInitiated=false){
 if(!status)return;
 if(icao.startsWith('FLARM:')){
  const track=(status.flarm?.tracks||[]).find(item=>'FLARM:'+String(item.id||'')===icao);
  if(!track)return;
  selected=icao;AircraftDetails.selectFlarm(track);renderAircraft();if(focus)FrwMap.focus(icao);return;
 }
 if(detachedPopup){
  if(/^[0-9A-F]{6}$/i.test(String(icao)))window.WorkspaceWindows?.publishSelection(icao);
  selected=icao;renderAircraft();if(focus)FrwMap.focus(icao);return;
 }
 if(userInitiated)window.WorkspaceWindows?.publishSelection(icao);
 selected=icao;AircraftDetails.select(icao,displayAircraft().find(row=>row.icao===icao),status.input,userInitiated);renderAircraft();if(focus)FrwMap.focus(icao);
}
window.addEventListener('frw-workspace-selection',event=>{
 const icao=String(event.detail?.icao||'');
 if(!/^[0-9A-F]{6}$/i.test(icao))return;
 if(detachedPopup){selected=icao;renderAircraft();return;}
 selectAircraft(icao,false,false);
});
function appendFlarmRows(body){
 const tracks=(status.flarm?.tracks||[]).filter(track=>Number.isFinite(track.expires_at)&&track.expires_at>Date.now()/1000);
 for(const track of tracks){
  const id='FLARM:'+String(track.id||''),tr=document.createElement('tr');if(id===selected)tr.className='selected';
  const first=document.createElement('td'),button=document.createElement('button');button.className='icao';button.textContent='FLARM';button.dataset.aircraft=id;button.setAttribute('aria-label','Show nearby FLARM traffic '+(track.callsign||track.registration||track.id));button.addEventListener('click',()=>selectAircraft(id,true));first.append(button);tr.append(first);
  const values=[track.callsign||track.registration||'Nearby aircraft','—','—',Number.isFinite(track.altitude_m)?`${Math.round(track.altitude_m)} m`:'—',Number.isFinite(track.ground_speed_kts)?`${track.ground_speed_kts.toFixed(1)} kt`:'—',Number.isFinite(track.heading_deg)?`${Math.round(track.heading_deg)}°`:'—','—','—','—',Number.isFinite(track.observed_at)?elapsed(Math.max(0,Date.now()/1000-track.observed_at))+' ago':'—'];
  for(const value of values){const td=document.createElement('td');td.textContent=String(value);tr.append(td);}body.append(tr);
 }
 if(tracks.length){$('table-empty').hidden=true;if(!status.aircraft.length)$('table-empty').textContent='Nearby FLARM traffic is shown below.';}
}
window.FrwSelectAircraft=(icao,focus=false,userInitiated=false)=>selectAircraft(icao,focus,userInitiated);
function drawRadar(){
 const canvas=$('radar'),rect=canvas.getBoundingClientRect();
 if(!status){
  canvas.getContext('2d').clearRect(0,0,canvas.width,canvas.height);
  $('radar-centre').textContent='Receiver unavailable · waiting for an update';
  $('radar-empty').hidden=false;
  return;
 }
 if(!rect.width)return;
 const scale=window.devicePixelRatio||1;
 canvas.width=rect.width*scale;canvas.height=rect.height*scale;
 const ctx=canvas.getContext('2d');ctx.scale(scale,scale);
 const w=rect.width,h=rect.height,cx=w/2,cy=h/2,r=Math.min(w,h)*.44,max=Number($('radar-range').value);
 ctx.clearRect(0,0,w,h);ctx.strokeStyle='#29485c';ctx.lineWidth=1;
 ctx.fillStyle='#8faebf';ctx.font='10px Segoe UI';
 for(let i=1;i<=4;i++){ctx.beginPath();ctx.arc(cx,cy,r*i/4,0,Math.PI*2);ctx.stroke();ctx.fillText(String(max*i/4),cx+5,cy-r*i/4+12);}
 for(let a=0;a<8;a++){const angle=a*Math.PI/4;ctx.beginPath();ctx.moveTo(cx,cy);ctx.lineTo(cx+Math.sin(angle)*r,cy-Math.cos(angle)*r);ctx.stroke();}
 ctx.fillText('N',cx-3,cy-r-9);ctx.fillText('E',cx+r+8,cy+3);ctx.fillText('S',cx-3,cy+r+16);ctx.fillText('W',cx-r-16,cy+3);
 const positions=displayAircraft().filter(row=>Number.isFinite(row.latitude)&&Number.isFinite(row.longitude));
 const antenna=Number.isFinite(config?.latitude)&&Number.isFinite(config?.longitude);
 const centre=antenna?[config.latitude,config.longitude]:positions.length?[positions[0].latitude,positions[0].longitude]:null;
 $('radar-centre').textContent=centre?centre[0].toFixed(4)+'°, '+centre[1].toFixed(4)+'° · '+(antenna?'antenna':'first aircraft'):'Set your antenna location in Receiver';
 $('radar-empty').hidden=positions.length>0;
 ctx.fillStyle='#b1cedc';ctx.beginPath();ctx.arc(cx,cy,3,0,Math.PI*2);ctx.fill();
 if(!centre)return;
 function point(lat,lon){
  const rad=Math.PI/180,a=centre[0]*rad,b=lat*rad,dl=(lon-centre[1])*rad,dlat=b-a;
  const distance=3440.065*2*Math.asin(Math.sqrt(Math.min(1,Math.sin(dlat/2)**2+Math.cos(a)*Math.cos(b)*Math.sin(dl/2)**2)));
  const bearing=Math.atan2(Math.sin(dl)*Math.cos(b),Math.cos(a)*Math.sin(b)-Math.sin(a)*Math.cos(b)*Math.cos(dl));
  return [cx+Math.sin(bearing)*distance/max*r,cy-Math.cos(bearing)*distance/max*r,distance];
 }
 for(const row of positions){
  const [x,y,distance]=point(row.latitude,row.longitude);if(distance>max)continue;
  const chosen=row.icao===selected,visual=FrwMap.getVisual(row,chosen);
  ctx.strokeStyle=visual.colors.trail;ctx.lineWidth=chosen?2:1;
  if(row.trail?.length>1){ctx.beginPath();row.trail.forEach(([lat,lon],i)=>{const [tx,ty]=point(lat,lon);if(i===0)ctx.moveTo(tx,ty);else ctx.lineTo(tx,ty);});ctx.stroke();}
  if(!FrwMap.drawRadarSymbol(ctx,row,x,y,chosen)){
   ctx.save();ctx.translate(x,y);ctx.rotate((row.track||0)*Math.PI/180);
   ctx.fillStyle=visual.colors.fill;ctx.strokeStyle=visual.colors.stroke;ctx.lineWidth=1;
   ctx.beginPath();ctx.moveTo(0,-7);ctx.lineTo(4,5);ctx.lineTo(0,2);ctx.lineTo(-4,5);ctx.closePath();ctx.fill();ctx.stroke();ctx.restore();
  }
  ctx.fillStyle=chosen?'#ffdf98':'#f8fafc';ctx.font=(chosen?'bold ':'')+'10px Segoe UI';
  const role=visual.role?(' · '+visual.role.tag):'';
  ctx.fillText((row.callsign||row.icao)+role,x+9,y+3);
 }
}
async function refreshLogs(){const lines=await api('logs');const text=lines.map(x=>`${x.time} [${x.source}] ${x.message}`).join('\n')||'No log events yet.';if(text===lastLogsText)return;lastLogsText=text;$('log-output').textContent=text;if($('follow-log').checked)$('log-output').scrollTop=$('log-output').scrollHeight;}
async function download(path,name){const response=await fetch('/api/'+path,{headers:{Authorization:'Bearer '+token}});if(!response.ok)throw new Error('Download failed.');downloadBlob(await response.blob(),name);}
function downloadBlob(blob,name){const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),3000);}
async function poll() {
  if (stopped) return;
  let statusReceived = false;
  try {
    const planefinderRevisionAtStart=planefinderRevision;
    status = await api('status');
    statusReceived = true;
    if(status.planefinder)status={...status,planefinder:mergePlaneFinderStatus(status.planefinder,planefinderRevisionAtStart)};
    const sharing=status.planefinder;
    const warning=$('planefinder-delivery-warning');
    warning.hidden=!(sharing?.enabled && (sharing.state==='rejected' || sharing.error_cause==='checking_station'));
    const warningText=warning.hidden?'':sharing.message;
    if(warning.textContent!==warningText)warning.textContent=warningText;
    if (statusPollError !== null && $('error').textContent === statusPollError) $('error').hidden = true;
    statusPollError = null;
    renderStatus();
    if (!config) refreshPanel('settings', loadSettings);
    refreshPanel('acars', refreshAcars);
    if (page === 'receiver-views') receiverViews.update(status, config);
    if (page === 'api-data') refreshPanel('api-data', () => apiData.load());
    refreshPanel('details', () => AircraftDetails.refresh());
    if (page === 'logs') refreshPanel('logs', refreshLogs);
    if (page === 'sharing' && !$('signup-panel').hidden) {
      refreshPanel('signup', refreshSignup);
    }
  } catch (e) {
    if (!statusReceived) {
      status = null;
      $('start').disabled = $('stop').disabled = true;
      $('planefinder-delivery-warning').hidden = true;
      $('connection').textContent = 'Disconnected';
      $('connection').className = 'pill problem';
      for (const id of ['metric-aircraft','metric-rate','metric-messages','metric-uptime','last-message',
                         'receiver-state','upload-state','mlat-state','feeder-state','transmission-state',
                         'feeder-monitor','input-label','contributor-status']) {
        $(id).textContent = '—';
      }
      renderPulse(null);
      renderAircraft();
      AircraftDetails.connectionError();
      if (page === 'receiver-views') receiverViews.update(null, config);
    }
    showNotice(e.message, true);
    if (!statusReceived) statusPollError = e.message;
  } finally {
    if (!stopped) setTimeout(poll, 1500);
  }
}

const refreshing = new Set();
async function refreshPanel(name, load) {
  if (refreshing.has(name)) return;
  refreshing.add(name);
  try {
    await load();
  } catch (error) {
    if (status && !stopped) showNotice(error.message, true);
  } finally {
    refreshing.delete(name);
  }
}

async function refreshSignup() {
  const value = await api('signup');
  if ($('signup-panel').hidden || !status) return;
  $('signup-text').textContent = value.text || 'Starting the official wizard…';
  $('signup-text').scrollTop = $('signup-text').scrollHeight;
  $('signup-answer').disabled = !value.running;
  if (signupRunning && !value.running) await loadSettings();
  signupRunning = value.running;
}

async function refreshAcars() {
  if (!window.FrwAcars) return;
  try {
    const feed = await api('acars/feed');
    window.FrwAcars.render(feed, {onSelect: selectAircraftFromAcars});
  } catch (error) {
    window.FrwAcars.setError(error.message);
  }
}

function selectAircraftFromAcars(icao) {
  const row = displayAircraft().find(item => item.icao === String(icao).toUpperCase());
  const statusMessage = $('acars-selection-status');
  if (!row) {
    statusMessage.textContent = 'No currently received aircraft matches this message. The ACARS feed remains available.';
    return;
  }
  statusMessage.textContent = `Selected aircraft ${row.callsign || row.icao}.`;
  selectAircraft(row.icao, false, true);
}

document.getElementById('acars-clear')?.addEventListener('click', () => {
  window.FrwAcars?.clearDisplay();
});
buildFields();
FrwMap.init(icao=>selectAircraft(icao,false,true));
loadAircraftKey();
$('aircraft-map-key').addEventListener('toggle',()=>{if($('aircraft-map-key').open)loadAircraftKey();});
const receiverViews = ReceiverViews.mount($('receiver-views'), {
  fetchPerformance: () => api('receiver-performance?hours=24&mode=live'),
  fetchCoverage: () => api('receiver-coverage?hours=24&mode=live')
});
const airframesViews = AirframesViews.mount($('airframes-root'), {api});
const apiData = ApiData.mount($('page-api-data'), {
  api,
  onMessage: showNotice,
  onInspect: detail => {
    selected = '';
    renderAircraft();
    navigate('overview');
    AircraftDetails.inspectApiResult(detail);
  }
});
AircraftDetails.init(icao=>api('aircraft/'+icao),()=>{selected='';renderAircraft();FrwMap.resize();},
  (icao, registration, provider, requestOptions) => api('aircraft/'+icao+'/photo', {registration, provider}, requestOptions),
  (icao, requestOptions) => api('aircraft/'+icao+'/enrichment', {}, requestOptions),
  () => airframesViews.lookupEnabled());
let copyFeedbackTimer;
$('pulse-copy').addEventListener('click', async () => {
  const summary = status?.reception?.summary;
  if (!summary || $('pulse-copy').disabled) return;
  clearTimeout(copyFeedbackTimer);
  try {
    await navigator.clipboard.writeText(summary);
    $('pulse-feedback').textContent = 'Copied';
  } catch {
    $('pulse-feedback').textContent = 'Clipboard unavailable';
  }
  copyFeedbackTimer = setTimeout(() => { $('pulse-feedback').textContent = ''; }, 4000);
});
DetailsWindow.init(AircraftDetails.root());
window.addEventListener('beforeunload', () => DetailsWindow.dispose(), {once: true});
const settingsSections = new Map();
for (const button of $('settings-sections').querySelectorAll('[data-page]')) {
  settingsSections.set(button.dataset.page, button);
  $('settings-select').add(new Option(button.textContent, button.dataset.page));
}
$('settings-select').onchange = event => navigate(event.target.value);
$('open-settings').onclick = () => navigate($('station-settings').dataset.section || 'receiver');
$('close-settings').onclick = () => $('station-settings').close();
$('station-settings').onclose = () => {
  if ($('station-settings').open) return;
  $('main').prepend($('notice'), $('error'));
  if (settingsSections.has(page)) navigate(document.querySelector('.nav[aria-current="page"]').dataset.page);
};
document.addEventListener('keydown', event => {
  if (event.ctrlKey && !event.altKey && !event.shiftKey && event.key === ',' && !document.querySelector('dialog[open]')) {
    event.preventDefault();
    $('open-settings').click();
  }
});
document.querySelectorAll('[data-page]').forEach(button=>button.addEventListener('click',()=>navigate(button.dataset.page)));
$('start').onclick=()=>action(async()=>{await api('start',{});showNotice('Receiver start requested. See Station health and Logs for its progress.');},$('start'));
$('stop').onclick=()=>action(async()=>{await api('stop',{});showNotice('Receiver and feeder stopped.');},$('stop'));
$('quit').onclick=()=>action(async()=>{await api('shutdown',{});DetailsWindow.dispose();stopped=true;showNotice('The app has closed. You can close this browser tab.');$('connection').textContent='App closed';$('start').disabled=true;$('stop').disabled=true;},$('quit'));
for(const [form,groups]of [['receiver-form',['receiver-fields','tuning-fields','location-fields']],['sharing-form',['sharing-fields']],['shared-output',['contributor-fields']],['advanced-form',['output-fields','operation-fields']]])$(form).onsubmit=e=>{e.preventDefault();action(()=>save(groups),e.submitter);};
$('key-form').onsubmit=e=>{e.preventDefault();action(async()=>{await api('key',{key:$('sharing-key').value.trim()});$('sharing-key').value='';await loadSettings();showNotice('Sharing key saved in Windows encrypted storage.');},e.submitter);};
$('clear-key').onclick=()=>action(async()=>{await api('key',{key:''});await loadSettings();showNotice('Stored sharing key removed.');},$('clear-key'));
$('planefinder-register-form').onsubmit=e=>{e.preventDefault();action(async()=>{
 if(planefinderRegistering)return;
 const coordinates=receiverLocation();
 if(!coordinates)throw new Error('Save the antenna latitude and longitude in Receiver before creating a code.');
 const email=$('planefinder-register-email').value.trim();
 if(!email||!$('planefinder-register-email').checkValidity())throw new Error('Enter a valid email address for the receiver code.');
 if(planefinderSettings&&(planefinderSettings.has_share_code||planefinderSettings.has_recovery_code))throw new Error('A receiver code is already stored or waiting to be saved. Save it or disconnect before creating another code.');
 planefinderRevision++;planefinderRegistering=true;planefinderRegistrationUncertain=false;renderPlaneFinder();
 try{
  const result=await api('planefinder/register-code',{email});
  planefinderSettings=result;
  status={...status,planefinder:result};
  if(result.has_share_code||result.has_recovery_code)planefinderRegistrationUncertain=false;
  renderPlaneFinder(result);
  if(planefinderSettings.has_recovery_code){
   $('planefinder-register-status').textContent=planefinderSettings.registration_warning||'Copy the receiver code below, paste it into the receiver share code field and save.';
  }else if(planefinderSettings.has_share_code){
   $('planefinder-register-status').textContent='Receiver code created and stored securely. Open your Plane Finder receiver account to link this code. Sharing remains off until you enable it below.';
  }else{
   planefinderRegistrationUncertain=true;
   $('planefinder-register-status').textContent='Plane Finder accepted the request, but no saved receiver code is visible yet. Check your Plane Finder receiver account before trying again.';
  }
 }catch(error){
  planefinderRegistrationUncertain=![400,401,403,422].includes(error.status);
  if(planefinderRegistrationUncertain){
   $('planefinder-register-status').textContent=`Could not confirm receiver-code creation. Check your Plane Finder receiver account before trying again. ${error.message}`;
  }else{
   $('planefinder-register-status').textContent=`Plane Finder did not create a receiver code. ${error.message}`;
  }
  throw error;
 }finally{
  planefinderRegistering=false;
  planefinderRevision++;
  renderPlaneFinder();
 }
},$('planefinder-register'));};
$('planefinder-copy-code').onclick=()=>action(async()=>{
 const result=await api('planefinder/copy-code',{});
 if(typeof result.share_code!=='string'||!result.share_code)throw new Error('No saved receiver code was returned.');
 try{
  await navigator.clipboard.writeText(result.share_code);
  const recovery=planefinderSettings?!!planefinderSettings.has_recovery_code:!!(status&&status.planefinder&&status.planefinder.has_recovery_code);
  $('planefinder-copy-status').textContent=recovery?'Receiver code copied. Paste it into the receiver share code field and save Plane Finder settings.':'Saved receiver code copied to the clipboard.';
 }
 catch(error){$('planefinder-copy-status').textContent='Could not access the clipboard. Check browser clipboard access and try again.';throw new Error('Clipboard access was denied.');}
},$('planefinder-copy-code'));
$('planefinder-support-form').onsubmit=e=>{e.preventDefault();action(async()=>{
 const coordinates=receiverLocation();
 if(!coordinates)throw new Error('Save the antenna latitude and longitude in Receiver before preparing the support email.');
 const draft=await api('planefinder/register',{});
 if(typeof draft.mailto!=='string'||!draft.mailto.startsWith('mailto:support@planefinder.net?'))throw new Error('The app did not return a valid Plane Finder support email draft.');
 $('planefinder-email-recipient').textContent='support@planefinder.net';
 $('planefinder-email-recipient').href='mailto:support@planefinder.net';
 $('planefinder-email-coordinates').textContent=coordinates;
 $('planefinder-email-open').href=draft.mailto;
 $('planefinder-email-draft').hidden=false;
 $('planefinder-support-status').textContent='Draft prepared. Review the recipient and coordinates below, then select “Open email draft” and send it yourself. No email was sent.';
},$('planefinder-support-register'));};
$('planefinder-share-code').addEventListener('input',()=>{planefinderRevision++;planefinderDirty=true;renderPlaneFinder();});
$('planefinder-enabled').addEventListener('change',()=>{planefinderRevision++;planefinderDirty=true;renderPlaneFinder();});
$('planefinder-metadata').addEventListener('change',()=>{planefinderRevision++;planefinderDirty=true;});
async function savePlaneFinder(codeOnly){
 if(planefinderSaving||planefinderRegistering)return;
 const code=$('planefinder-share-code').value.trim();
 const enabled=$('planefinder-enabled').checked;
 const metadata=$('planefinder-metadata').checked;
 if(codeOnly&&!code)return;
 if(!codeOnly&&enabled&&!code&&!planefinderSettings?.has_share_code)throw new Error('Enter a Plane Finder receiver share code before enabling sharing.');
 const payload=codeOnly?{}:{enabled,receive_metadata:metadata};
 if(code)payload.share_code=code;
 planefinderRevision++;planefinderSaving=true;
 renderPlaneFinder();
 try{
  const saved=await api('planefinder',payload);
  if(code&&!saved.has_share_code)throw new Error('The receiver code was not confirmed as saved. Your entry is still in the field.');
  if($('planefinder-share-code').value.trim()===code)$('planefinder-share-code').value='';
  planefinderDirty=!!$('planefinder-share-code').value||enabled!==$('planefinder-enabled').checked||
   metadata!==$('planefinder-metadata').checked||(codeOnly&&(enabled!==saved.enabled||metadata!==saved.receive_metadata));
  planefinderSettings=saved;
  if(status)status={...status,planefinder:saved};
  showNotice(saved.save_notice||(codeOnly?'Receiver code saved securely.':
   saved.enabled?'Plane Finder settings saved. Check its status below.':'Plane Finder settings saved. Sharing is off.'));
 }finally{
  planefinderSaving=false;
  planefinderRevision++;
  renderPlaneFinder();
 }
}
$('planefinder-save-code').onclick=()=>action(()=>savePlaneFinder(true));
$('planefinder-form').onsubmit=e=>{e.preventDefault();action(()=>savePlaneFinder(false));};
$('planefinder-disconnect').onclick=()=>action(async()=>{
 if(planefinderSaving||planefinderRegistering)return;
 planefinderRevision++;
 const mutationRevision=planefinderRevision;
 planefinderSaving=true;
 renderPlaneFinder();
 try{
  planefinderSettings=await api('planefinder/disconnect',{});
  if(planefinderRevision===mutationRevision){
   planefinderDirty=false;
   $('planefinder-share-code').value='';
  }
  await loadPlaneFinder();
  showNotice('Plane Finder disconnected and its saved code removed.');
 }finally{planefinderSaving=false;planefinderRevision++;renderPlaneFinder();}
},$('planefinder-disconnect'));
$('scan').onclick=()=>action(async()=>{$('devices').textContent='Scanning Windows USB devices…';const value=await api('devices');$('devices').replaceChildren();if(value.error)$('devices').textContent=value.error;else if(!value.devices.length)$('devices').textContent='No matching USB radio was found. Connect the receiver, then scan again. Driver and hardware support must be checked on the actual device.';else for(const device of value.devices){const div=document.createElement('div');div.textContent=`${device.FriendlyName||'USB receiver'} · ${device.Status}\n${device.InstanceId}`;$('devices').append(div);}},$('scan'));
 $('flarm-scan').onclick=()=>action(scanFlarmDevices,$('flarm-scan'));
 $('flarm-device').onchange=$('flarm-enabled').onchange=()=>{flarmDirty=true;};
 $('flarm-save').onclick=()=>action(saveFlarm,$('flarm-save'));
$('register').onclick=()=>action(async()=>{await api('signup/start',{});signupRunning=true;$('signup-panel').hidden=false;showNotice('Official registration opened. Answer each prompt below.');},$('register'));
$('cancel-register').onclick=()=>action(async()=>{await api('signup/stop',{});await loadSettings();showNotice('Registration closed.');},$('cancel-register'));
$('signup-form').onsubmit=e=>{e.preventDefault();action(async()=>{await api('signup/answer',{answer:$('signup-answer').value});$('signup-answer').value='';$('signup-answer').focus();},e.submitter);};
$('ini-file').onchange=()=>action(async()=>{const file=$('ini-file').files[0];if(!file)return;if(file.size>65536)throw new Error('Choose an INI file smaller than 64 KB.');$('ini-text').value=await file.text();$('apply-ini').disabled=true;});
$('ini-text').oninput=()=>{$('apply-ini').disabled=true;importPreview='';};
$('preview-ini').onclick=()=>action(async()=>{const text=$('ini-text').value,value=await api('import',{text});importPreview=text;$('import-result').hidden=false;$('import-result').textContent=`Input: ${value.settings.receiver}\nSharing key in file: ${value.has_imported_key?'yes — will be stored securely':'no'}\n\n${value.warnings.length?value.warnings.join('\n'):'All imported options mapped.'}`;$('apply-ini').disabled=false;},$('preview-ini'));
$('apply-ini').onclick=()=>action(async()=>{if(importPreview!==$('ini-text').value)throw new Error('Preview the changed INI again.');const value=await api('import/apply',{text:importPreview});$('ini-text').value='';importPreview='';$('apply-ini').disabled=true;await loadSettings();showNotice('Imported settings saved. '+value.warnings.join(' '));});
$('export-ini').onclick=()=>action(()=>download('export','fr24feed.ini'),$('export-ini'));
$('diagnostics').onclick=()=>action(()=>download('diagnostics','omniradar-diagnostics.zip'),$('diagnostics'));
$('search').oninput=renderAircraft;
document.querySelectorAll('[data-sort-aircraft]').forEach(button=>{
 button.addEventListener('click',()=>setAircraftSort(button.dataset.sortAircraft));
});
$('radar-range').onchange=drawRadar;window.addEventListener('resize',drawRadar);
$('csv').onclick=()=>{if(!status)return;const keys=['icao','callsign','latitude','longitude','distance_nm','altitude','altitude_source','altitude_baro','altitude_gnss','groundspeed','indicated_airspeed','true_airspeed','mach','track','heading','vertical_rate','vr_source','roll','squawk','on_ground','wake_vortex','category','emergency_state','selected_altitude','baro_pressure_setting','signal_dbfs','corrected_bits','supported_bds','wind_speed','wind_direction','static_air_temperature','data_source','df','typecode','bds','receiver_clock_ticks','last_raw_frame','messages','seen'];const cell=value=>{const raw=Array.isArray(value)?value.join(', '):value;return '"'+String(raw??'').replace(/^[=+@-]/,"'$&").replaceAll('"','""')+'"';};const text='\uFEFF'+[keys.join(','),...filteredAircraft().map(row=>keys.map(key=>cell(row[key])).join(','))].join('\r\n');downloadBlob(new Blob([text],{type:'text/csv;charset=utf-8'}),'aircraft.csv');};
OmniConsole.mount({api,navigate,map:FrwMap,reading:()=>status,stopped:()=>stopped});
if(['page:receiver-views','page:logs'].includes(detachedWorkspace))navigate(detachedWorkspace.slice('page:'.length));
loadSettings().catch(error=>showNotice(error.message,true)).finally(()=>{
 poll();
 action(loadPlaneFinder);
 action(loadFlarm);
});
$('quit-footer').onclick=$('quit').onclick;
