const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const SURAT = [21.1890, 72.8140];
const BLOOD_TYPES = ['O-', 'O+', 'A-', 'A+', 'B-', 'B+', 'AB-', 'AB+'];
const STORAGE_DONOR = 'bloodbridge.demo.donorId';
const STORAGE_DONOR_TOKEN = 'bloodbridge.demo.donorToken';
const STORAGE_REQUEST_TOKENS = 'bloodbridge.demo.requestTokens';
const STORAGE_BANK_AUTH = 'bloodbridge.bank.accessToken';
let demoMode = true;
let bankSession = null;
let banks = [];
let map = null;
let requestMarker = null;
let bankMarkers = [];
let installPrompt = null;
let toastTimer = null;
let activeRequestId = null;
let requestPollTimer = null;
let requestPollStarted = 0;

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function showToast(message, error = false) {
  const toast = $('#toast'); toast.textContent = message; toast.style.background = error ? '#8e2738' : '#25262a';
  toast.classList.add('show'); clearTimeout(toastTimer); toastTimer = setTimeout(() => toast.classList.remove('show'), 3000);
}
async function api(url, options = {}) {
  const headers = {'Content-Type':'application/json', ...(options.headers || {})};
  const donorToken = localStorage.getItem(STORAGE_DONOR_TOKEN);
  if (donorToken) headers['X-Donor-Token'] = donorToken;
  const bankToken = localStorage.getItem(STORAGE_BANK_AUTH);
  if (bankToken) headers['Authorization'] = `Bearer ${bankToken}`;
  const requestId = String(url).match(/\/(?:emergency-requests|requests)\/(\d+)\//)?.[1];
  if (requestId) {
    try {
      const requestTokens = JSON.parse(localStorage.getItem(STORAGE_REQUEST_TOKENS) || '{}');
      if (requestTokens[requestId]) headers['X-Request-Token'] = requestTokens[requestId];
    } catch (_) { /* Invalid local cache must not crash the app. */ }
  }
  let response;
  try { response = await fetch(url, {...options, headers}); }
  catch (err) { throw new Error('Could not reach BloodBridge. Check your connection and try again.'); }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.message || `Request failed (${response.status})`);
  return body;
}
function numberText(value) { return new Intl.NumberFormat('en-IN').format(Number(value || 0)); }
function setView(name) {
  $$('.view').forEach(v => v.classList.toggle('active', v.id === `view-${name}`));
  $$('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.view === name));
  const labels = {home:'Overview',request:'Emergency request',donor:'Donor profile',banks:'Blood banks & map',alerts:'Donor alerts'};
  $('#page-label').textContent = labels[name] || 'Overview';
  $('.sidebar').classList.remove('open'); window.scrollTo({top:0,behavior:'smooth'});
  if (name === 'banks') setTimeout(() => map?.invalidateSize(), 120);
  if (name === 'alerts') loadAlerts();
  if (name === 'donor') loadDonorProfile();
  if (name === 'request' && activeRequestId) refreshRequestStatus(activeRequestId, false);
  location.hash = name === 'home' ? 'home' : name;
}
const dateLabel = $('#local-date');
if (dateLabel) dateLabel.textContent = new Intl.DateTimeFormat('en-IN',{weekday:'long',month:'long',day:'numeric'}).format(new Date()).toUpperCase();
$$('.nav-item').forEach(button => button.addEventListener('click', () => setView(button.dataset.view)));
$$('[data-go]').forEach(button => button.addEventListener('click', () => setView(button.dataset.go)));
$('#mobile-menu').addEventListener('click', () => $('.sidebar').classList.toggle('open'));
document.addEventListener('click', event => { if (window.innerWidth <= 860 && $('.sidebar').classList.contains('open') && !$('.sidebar').contains(event.target) && event.target.id !== 'mobile-menu') $('.sidebar').classList.remove('open'); });
window.addEventListener('online', () => { $('#offline-banner').classList.add('hidden'); refreshDashboard(); });
window.addEventListener('offline', () => $('#offline-banner').classList.remove('hidden'));
if (!navigator.onLine) $('#offline-banner').classList.remove('hidden');

async function refreshDashboard() {
  try {
    const [stats, requests] = await Promise.all([api('/api/dashboard/stats'), api('/api/emergency-requests')]);
    const d = stats.dashboard || {};
    $('#stat-banks').textContent = numberText(d.total_blood_banks);
    $('#stat-units').textContent = numberText(d.available_blood_units);
    $('#stat-requests').textContent = numberText(d.total_emergency_requests);
    $('#hero-bank-count').textContent = String(d.total_blood_banks || 0).padStart(2,'0');
    $('#hero-donor-count').textContent = String(d.total_donors || 0).padStart(2,'0');
    renderRequests(requests.requests || []);
    await loadRisk();
  } catch (e) {
    $('#recent-requests').innerHTML = `<div class="empty-state">${escapeHtml(e.message)}</div>`;
    $('#risk-list').innerHTML = '<div class="empty-state">Risk outlook unavailable while offline.</div>';
  }
}
function renderRequests(requests) {
  const host = $('#recent-requests');
  if (!requests.length) { host.innerHTML = '<div class="empty-state">No requests yet. A new request will appear here.</div>'; return; }
  host.innerHTML = requests.slice(0,4).map(item => `<div class="activity-item"><span class="activity-blood">${escapeHtml(item.blood_type)}</span><div class="activity-copy"><strong>${escapeHtml(item.units_required)} units · ${escapeHtml((item.urgency || 'medium').toUpperCase())}</strong><small>Nearby area · Request #${escapeHtml(item.id)}</small></div><span class="status-pill ${escapeHtml(item.status)}">${escapeHtml((item.status || 'pending').replace('_',' '))}</span><button class="activity-open" type="button" data-open-request="${escapeHtml(item.id)}" aria-label="Track request ${escapeHtml(item.id)}">↗</button></div>`).join('');
  $$('[data-open-request]', host).forEach(button => button.addEventListener('click', () => {
    activeRequestId = Number(button.dataset.openRequest);
    setView('request');
  }));
}

async function loadRisk() {
  let payload = await api('/api/predictions/dashboard?region=Surat');
  if (!payload.count) {
    try { await api('/api/predictions/run', {method:'POST', body:JSON.stringify({days:365})}); payload = await api('/api/predictions/dashboard?region=Surat'); }
    catch (e) { $('#risk-list').innerHTML = `<div class="empty-state">${escapeHtml(e.message)}</div>`; return; }
  }
  const risks = payload.predictions || [];
  const suggestion = $('#camp-suggestion');
  const highRisk = risks.filter(row => (row.risk_score || '').toLowerCase() === 'high');
  if (highRisk.length) {
    suggestion.classList.remove('hidden');
    suggestion.innerHTML = `<span class="camp-icon">♧</span><span><strong>Community camp planning signal:</strong> ${highRisk.map(row => escapeHtml(row.blood_type)).join(', ')} ${highRisk.length===1?'shows':'show'} elevated heuristic shortage risk in Surat. Consider a voluntary collection drive with licensed partners; this is not a clinical or validated forecast.</span>`;
  } else { suggestion.classList.add('hidden'); suggestion.textContent=''; }
  if (!risks.length) { $('#risk-list').innerHTML = '<div class="empty-state">No historical demand data is available yet.</div>'; return; }
  const level = {high:82,medium:54,low:25};
  $('#risk-list').innerHTML = risks.map(row => { const risk=(row.risk_score||'low').toLowerCase(); return `<div class="risk-row"><strong class="blood-group">${escapeHtml(row.blood_type)}</strong><div class="risk-track"><i class="${escapeHtml(risk)}" style="width:${level[risk] || 25}%"></i></div><span class="risk-status ${escapeHtml(risk)}">${escapeHtml(risk)}</span><small class="risk-source">${escapeHtml(row.data_source || 'Source unknown')}</small></div>`; }).join('');
}

async function loadBanks() {
  try {
    const payload = await api(`/api/blood-banks/nearby?lat=${SURAT[0]}&long=${SURAT[1]}&radius=500`);
    banks = payload.blood_banks || [];
    $('#bank-count').textContent = banks.length;
    renderBanks(); initMap(); populateStockSelector(); loadBankQueue();
  } catch(e) {
    $('#bank-list').innerHTML = `<div class="empty-state">${escapeHtml(e.message)}</div>`;
    $('#bank-count').textContent = '—';
  }
}
function renderBanks() {
  const host = $('#bank-list');
  if (!banks.length) { host.innerHTML = '<div class="empty-state">No banks are listed yet.</div>'; return; }
  host.innerHTML = banks.map(bank => {
    const stocks = (bank.stock || []).filter(row => Number(row.units_available) > 0).sort((a,b)=>BLOOD_TYPES.indexOf(a.blood_type)-BLOOD_TYPES.indexOf(b.blood_type));
    const snippets = stocks.slice(0,5).map(row=>`<span class="stock-chip"><b>${escapeHtml(row.blood_type)}</b> ${escapeHtml(row.units_available)}</span>`).join('') || '<span class="stock-chip">No listed units</span>';
    const url = `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(`${bank.latitude},${bank.longitude}`)}`;
    const sourceLabel = demoMode ? 'Demo location · inventory is simulated' : (bank.verified ? 'Verified partner · confirm availability directly' : 'Verification pending');
    return `<article class="bank-card"><div class="bank-card-head"><span class="bank-symbol">✚</span><div class="bank-details"><strong>${escapeHtml(bank.name)}</strong><small>${escapeHtml(sourceLabel)}</small></div><span class="distance-tag">${escapeHtml(Number(bank.distance_km||0).toFixed(1))} km</span></div><div class="bank-stocks">${snippets}</div><div class="bank-links"><a href="${url}" target="_blank" rel="noreferrer">Open directions ↗</a></div></article>`;
  }).join('');
}
function initMap() {
  if (!window.L) { $('#map').innerHTML = '<div class="empty-state">Interactive map needs an internet connection. Use the directions links below.</div>'; return; }
  if (!map) { map = L.map('map', {scrollWheelZoom:false}).setView(SURAT, 12); L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom:19, attribution:'© OpenStreetMap'}).addTo(map); }
  bankMarkers.forEach(marker => marker.remove()); bankMarkers=[];
  banks.forEach(bank => {
    const marker=L.marker([bank.latitude,bank.longitude]).addTo(map).bindPopup(`<strong>${escapeHtml(bank.name)}</strong><br>${demoMode?'Simulated inventory':'Partner-reported inventory; confirm directly'}`);
    bankMarkers.push(marker);
  });
  if (!requestMarker) requestMarker=L.circleMarker(SURAT,{radius:7,color:'#477daf',fillColor:'#6ba2d1',fillOpacity:.95,weight:2}).addTo(map).bindPopup(demoMode ? 'Surat demo center' : 'Surat network center');
  if (banks.length) { const group=L.featureGroup([...bankMarkers,requestMarker]); map.fitBounds(group.getBounds().pad(.18), {maxZoom:13}); }
}
function populateStockSelector() {
  const select=$('#stock-bank');
  const options = demoMode ? banks : (bankSession?.banks || []);
  select.innerHTML=options.map(bank=>`<option value="${bank.id}">${escapeHtml(bank.name.replace('Demo · ',''))}${bank.verified?'':' · pending verification'}</option>`).join('');
}

async function loadBankQueue() {
  const host = $('#bank-queue-list');
  if (!demoMode && !bankSession?.banks?.length) return;
  const bankId = $('#stock-bank').value || (demoMode ? banks[0]?.id : bankSession?.banks?.[0]?.id);
  if (!bankId) { host.innerHTML='<div class="empty-state">Register or select a bank location to see matched requests.</div>'; return; }
  try {
    const payload = await api(`/api/blood-banks/${bankId}/requests`);
    const requests = payload.requests || [];
    if (!requests.length) { host.innerHTML='<div class="empty-state">No active requests are matched to this location.</div>'; return; }
    host.innerHTML = requests.map(item => `<div class="queue-row"><span class="activity-blood">${escapeHtml(item.blood_type)}</span><div class="queue-main"><strong>${escapeHtml(item.units_required)} units · ${escapeHtml((item.urgency||'normal').toUpperCase())} priority</strong><small>${escapeHtml(item.destination||'Hospital')} · ${escapeHtml(item.distance_km)} km · Request #${escapeHtml(item.id)}</small></div><div class="queue-actions"><button class="button button-secondary button-small" data-fulfill-request="${escapeHtml(item.id)}" type="button">Mark fulfilled</button></div></div>`).join('');
    $$('[data-fulfill-request]',host).forEach(button=>button.addEventListener('click',async()=>{
      button.disabled=true;
      try { await api(`/api/emergency-requests/${button.dataset.fulfillRequest}/status`,{method:'PUT',body:JSON.stringify({status:'fulfilled'})}); showToast('Request marked fulfilled.'); await Promise.all([loadBankQueue(),refreshDashboard()]); }
      catch(e){button.disabled=false;showToast(e.message,true);}
    }));
  } catch(e) { host.innerHTML=`<div class="empty-state">${escapeHtml(e.message)}</div>`; }
}
$('#refresh-bank-queue').addEventListener('click',loadBankQueue);
$('#stock-bank').addEventListener('change',loadBankQueue);

function showBankSession(user, ownedBanks) {
  bankSession = {user, banks:ownedBanks || []};
  $('#bank-auth-panel').classList.add('hidden');
  $('#bank-owner-panel').classList.toggle('hidden', !bankSession.banks.length);
  $('#bank-request-queue').classList.toggle('hidden', !bankSession.banks.length);
  $('#bank-register-panel').classList.toggle('hidden', bankSession.banks.length > 0);
  $('#stock-controls').classList.toggle('hidden', bankSession.banks.length === 0);
  $('#bank-owner-name').textContent = bankSession.banks.length ? `${user.name} · ${bankSession.banks.length} bank location${bankSession.banks.length===1?'':'s'}` : '';
  const verified = bankSession.banks.length > 0 && bankSession.banks.every(bank=>bank.verified);
  $('#bank-verification-note').textContent = bankSession.banks.length ? (verified?'Verified network partner':'Verification pending — stock is not used for emergency matching yet.') : '';
  $('#bank-owner-status').textContent = bankSession.banks.length ? (verified?'VERIFIED PARTNER':'PENDING REVIEW') : '';
  populateStockSelector();
}

async function configureBankDashboard() {
  try {
    const health = await api('/api/health');
    demoMode = Boolean(health.demo_data);
    $('#bank-dashboard-mode').textContent = demoMode ? 'BANK DASHBOARD · DEMO MODE' : 'PARTNER BANK PORTAL';
    $('#bank-dashboard-note').textContent = demoMode ? 'Prototype inventory only; confirm all availability directly.' : 'Only verified partner banks appear in public search and emergency matching.';
    $('.demo-pill').innerHTML = `<i></i> ${demoMode ? 'DEMO NETWORK' : 'PARTNER NETWORK'}`;
    const banner = $('.simulated-banner');
    banner.innerHTML = demoMode ? '<span class="info-dot">i</span><span><strong>Demonstration data</strong> — Bank inventory, donor profiles and forecast history are simulated, not verified live availability.</span>' : '<span class="info-dot">i</span><span><strong>Partner-reported data</strong> — Only verified bank locations are listed. Stock status is not independently verified; call the bank before travel.</span>';
    banner.classList.toggle('production-banner', !demoMode);
    $('#hero-mode').textContent = demoMode ? 'LIVE DEMO' : 'PARTNER NETWORK';
    $('#stock-mode-tag').innerHTML = `<i></i> ${demoMode ? 'DEMO INVENTORY' : 'VERIFIED PARTNERS'}`;
    $('#bank-map-legend').textContent = demoMode ? 'Demo blood bank' : 'Verified partner bank';
    $('#request-map-legend').textContent = demoMode ? 'Surat demo center' : 'Surat network center';
    $('#risk-data-note').textContent = demoMode
      ? 'ⓘ  Heuristic signal based on simulated historical data. Confirm stock directly with a blood bank.'
      : 'ⓘ  Heuristic signal from stored, unverified historical data. It is not a validated forecast.';
    $('#banks-intro').textContent = demoMode
      ? 'Explore the simulated Surat network. Listed inventory is not live or verified.'
      : 'Explore verified partner locations. Stock levels are partner-reported and should be confirmed directly.';
    if (demoMode) {
      $('#bank-auth-panel').classList.add('hidden');
      $('#bank-register-panel').classList.add('hidden');
      $('#bank-owner-panel').classList.add('hidden');
      $('#stock-controls').classList.remove('hidden');
      $('#bank-request-queue').classList.remove('hidden');
      $('#bank-owner-status').textContent = 'DEMO INVENTORY';
      return;
    }
    $('#bank-auth-panel').classList.remove('hidden');
    $('#bank-request-queue').classList.add('hidden');
    $('#stock-controls').classList.add('hidden');
    const token = localStorage.getItem(STORAGE_BANK_AUTH);
    if (!token) return;
    const who = await api('/api/auth/me');
    if (who.user.role !== 'blood_bank') throw new Error('Sign in with a blood-bank partner account.');
    const owned = await api('/api/blood-banks/mine');
    showBankSession(who.user, owned.blood_banks || []);
  } catch(e) {
    localStorage.removeItem(STORAGE_BANK_AUTH);
    $('#bank-auth-message').textContent = e.message;
    $('#bank-auth-panel').classList.remove('hidden');
    $('#stock-controls').classList.add('hidden');
  }
}

async function bankLogin(email, password) {
  const response = await api('/api/auth/login',{method:'POST',body:JSON.stringify({email,password})});
  if(response.user.role !== 'blood_bank') throw new Error('This account is not registered as a blood-bank partner.');
  localStorage.setItem(STORAGE_BANK_AUTH,response.access_token);
  const owned = await api('/api/blood-banks/mine');
  showBankSession(response.user,owned.blood_banks||[]);
  $('#bank-auth-message').textContent='';
  await loadBanks();
}

$('#bank-login-form').addEventListener('submit',async event=>{
  event.preventDefault();
  try {await bankLogin($('#bank-email').value.trim(),$('#bank-password').value);showToast('Partner bank signed in.');}
  catch(e){$('#bank-auth-message').textContent=e.message;showToast(e.message,true);}
});
$('#bank-create-account').addEventListener('click',async()=>{
  const email=$('#bank-email').value.trim(), password=$('#bank-password').value;
  if(!email||password.length<8){showToast('Enter a work email and password of at least 8 characters.',true);return;}
  try {
    await api('/api/auth/register',{method:'POST',body:JSON.stringify({name:'Blood Bank Partner',email,password,role:'blood_bank'})});
    await bankLogin(email,password);
    showToast('Partner account created. Add a bank location for admin review.');
  } catch(e){$('#bank-auth-message').textContent=e.message;showToast(e.message,true);}
});
$('#bank-register-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const payload={name:$('#registered-bank-name').value.trim(),contact_phone:$('#registered-bank-phone').value.trim(),latitude:Number($('#registered-bank-lat').value),longitude:Number($('#registered-bank-lon').value)};
  try {
    await api('/api/blood-banks/register',{method:'POST',body:JSON.stringify(payload)});
    const owned=await api('/api/blood-banks/mine');
    showBankSession(bankSession.user,owned.blood_banks||[]);
    $('#bank-auth-message').textContent='Location submitted. An administrator must verify it before matching can use its stock.';
    await loadBanks();showToast('Bank location submitted for verification.');
  } catch(e){showToast(e.message,true);}
});
$('#bank-logout').addEventListener('click',()=>{
  localStorage.removeItem(STORAGE_BANK_AUTH);bankSession=null;
  $('#bank-auth-panel').classList.remove('hidden');$('#bank-owner-panel').classList.add('hidden');$('#bank-register-panel').classList.add('hidden');$('#stock-controls').classList.add('hidden');$('#bank-request-queue').classList.add('hidden');
  showToast('Signed out of the partner portal.');
});

$('#units-minus').addEventListener('click',()=>$('#units').value=Math.max(1,Number($('#units').value||1)-1));
$('#units-plus').addEventListener('click',()=>$('#units').value=Math.min(100,Number($('#units').value||1)+1));
$('#parse-button').addEventListener('click',async()=>{
  const text=$('#request-text').value.trim(); if(!text){showToast('Add a short request description first.',true);return;}
  try { const response=await api('/api/emergency-requests/parse',{method:'POST',body:JSON.stringify({text})}); const p=response.parsed;
    if(p.blood_type) $('#blood-type').value=p.blood_type;
    if(p.quantity_units) $('#units').value=p.quantity_units;
    $('#urgency').value=p.urgency_level;
    const missing=[]; if(!p.blood_type) missing.push('blood group'); if(!p.quantity_units) missing.push('number of units');
    $('#parse-note').textContent=missing.length?`Could not identify ${missing.join(' or ')} — please select manually.`:'Details suggested. Please review them.';
  } catch(e){showToast(e.message,true);}
});
const SpeechRecognition=window.SpeechRecognition||window.webkitSpeechRecognition;
$('#voice-button').addEventListener('click',()=>{
  if(!SpeechRecognition){showToast('Voice input is not supported in this browser. Type the request instead.',true);return;}
  const recognition=new SpeechRecognition(); recognition.lang='en-IN'; recognition.interimResults=false;
  $('#voice-button').classList.add('recording'); recognition.onresult=e=>{const phrase=e.results[0][0].transcript;$('#request-text').value=phrase;$('#parse-button').click();};
  recognition.onerror=()=>showToast('Voice input stopped. Please type or try again.',true); recognition.onend=()=>$('#voice-button').classList.remove('recording'); recognition.start();
});
function useLocation(latId,lonId) {
  if(!navigator.geolocation){showToast('Location is not available in this browser.',true);return;}
  navigator.geolocation.getCurrentPosition(pos=>{$(`#${latId}`).value=pos.coords.latitude.toFixed(6);$(`#${lonId}`).value=pos.coords.longitude.toFixed(6);showToast('Location added. Please confirm it is correct.');},()=>showToast('Could not access your location. Enter coordinates manually.',true),{timeout:10000,enableHighAccuracy:true});
}
$('#locate-button').addEventListener('click',()=>useLocation('latitude','longitude'));
$('#donor-locate-button').addEventListener('click',()=>useLocation('donor-latitude','donor-longitude'));
$('#submit-request').addEventListener('click',async()=>{
  const btn=$('#submit-request'); const payload={raw_text:$('#request-text').value.trim(),blood_type:$('#blood-type').value,units_required:Number($('#units').value),urgency:$('#urgency').value,hospital_name:$('#hospital').value.trim()||'Location provided by requester',latitude:Number($('#latitude').value),longitude:Number($('#longitude').value)};
  if(!payload.blood_type){showToast('Choose a blood group.',true);return;} if(!Number.isInteger(payload.units_required)||payload.units_required<1){showToast('Enter a valid number of units.',true);return;}
  btn.disabled=true;btn.textContent='Checking listed availability…';
  try {
    const response=await api('/api/emergency-requests/create',{method:'POST',body:JSON.stringify(payload)});
    renderRequestResult(response); await refreshDashboard(); await loadBanks(); showToast(demoMode ? 'Request added to the demo network.' : 'Request added to the partner network.');
  } catch(e){showToast(e.message,true);} finally{btn.disabled=false;btn.innerHTML='Check availability <span>→</span>';}
});
function renderRequestResult(response) {
  activeRequestId = Number(response.request.id);
  localStorage.setItem('bloodbridge.demo.latestRequestId', String(activeRequestId));
  try {
    const requestTokens = JSON.parse(localStorage.getItem(STORAGE_REQUEST_TOKENS) || '{}');
    if (response.request_token) requestTokens[String(activeRequestId)] = response.request_token;
    localStorage.setItem(STORAGE_REQUEST_TOKENS, JSON.stringify(requestTokens));
  } catch (_) { showToast('Request created, but private tracking token could not be saved. Keep this tab open.'); }
  clearInterval(requestPollTimer);
  const host = $('#request-result');
  host.classList.remove('hidden');
  host.scrollIntoView({behavior:'smooth',block:'center'});
  renderRequestStatus(response.request.id, response.request, response.matched_bank, response.donor_alerts || []);
  requestPollStarted = Date.now();
  requestPollTimer = setInterval(() => {
    if (Date.now() - requestPollStarted > 180000) { clearInterval(requestPollTimer); return; }
    refreshRequestStatus(activeRequestId, true);
  }, 10000);
  if (map && requestMarker) {
    requestMarker.setLatLng([Number($('#latitude').value), Number($('#longitude').value)]);
  }
}

function renderRequestStatus(id, req, bank, alerts = []) {
  const host = $('#request-result');
  const state = (req.status || 'pending').toLowerCase();
  const terminal = ['fulfilled','cancelled','expired'].includes(state);
  const bankMatched = Boolean(bank) || state === 'matched_bank' || (state === 'fulfilled' && req.matched_bank_id);
  const donorMatched = state === 'matched_donor';
  const alertCount = alerts.length;
  const heading = state === 'matched_bank' ? 'A listed bank match is reserved' : state === 'matched_donor' ? 'A donor has responded' : state === 'fulfilled' ? 'Request marked fulfilled' : state === 'cancelled' ? 'Request cancelled' : state === 'expired' ? 'Request expired' : bankMatched ? 'Bank match in progress' : alertCount ? 'Donor safety net activated' : 'Request is being coordinated';
  const statusClass = state === 'matched_bank' || state === 'fulfilled' ? 'success' : state === 'matched_donor' ? 'matched' : state === 'cancelled' || state === 'expired' ? 'closed' : 'pending';
  const steps = [
    {label:'Request received', done:true},
    {label:bankMatched ? 'Nearby bank matched' : alertCount ? `${alertCount} donor alert${alertCount===1?'':'s'} sent` : 'Checking listed availability', done:bankMatched || alertCount > 0},
    {label:state === 'matched_donor' ? 'Donor response received' : bankMatched ? 'Stock reserved' : 'Waiting for response', done:donorMatched || bankMatched},
    {label:state === 'fulfilled' ? 'Marked fulfilled' : 'Confirm directly with the bank', done:state === 'fulfilled'}
  ];
  const route = bank?.blood_bank ? `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(`${bank.blood_bank.latitude},${bank.blood_bank.longitude}`)}` : null;
  const bankHtml = bank?.blood_bank ? `<div class="result-bank"><span>✚</span><div><strong>${escapeHtml(bank.blood_bank.name)}</strong><small>${escapeHtml(bank.distance_km)} km away · Confirm availability directly</small></div>${route ? `<a class="route-link" href="${route}" target="_blank" rel="noreferrer">Route ↗</a>` : ''}</div>` : '';
  const stepsHtml = steps.map((step,index)=>`<div class="tracker-step ${step.done?'done':''} ${index===steps.findIndex(item=>!item.done)?'current':''}"><span class="tracker-check">${step.done?'✓':String(index+1).padStart(2,'0')}</span><span>${escapeHtml(step.label)}</span></div>`).join('');
  host.className = `result-panel ${statusClass}`;
  host.innerHTML = `<div class="tracker-heading"><div><p class="eyebrow">REQUEST TRACKER · #${escapeHtml(id)}</p><h3>${escapeHtml(heading)}</h3><p>${escapeHtml(req.units_required)} unit${Number(req.units_required)===1?'':'s'} of ${escapeHtml(req.blood_type)} · ${escapeHtml((req.urgency||'medium').toUpperCase())} priority</p></div><span class="status-pill ${escapeHtml(state)}">${escapeHtml(state.replaceAll('_',' '))}</span></div><div class="tracker-steps">${stepsHtml}</div>${bankHtml}<p class="tracker-note">Status refreshes automatically for a short time. Donor identity, phone and exact location stay private. ${demoMode?'Demo inventory is simulated.':'Partner inventory is self-reported.'} Confirm availability directly with the blood bank.</p><div class="tracker-actions"><button class="button button-outline button-small" data-refresh-request="${escapeHtml(id)}">↻ Refresh status</button>${!terminal?`<button class="button button-outline button-small cancel-request" data-cancel-request="${escapeHtml(id)}">Cancel request</button>`:''}</div>`;
  host.querySelector('[data-refresh-request]')?.addEventListener('click',()=>refreshRequestStatus(id,false));
  host.querySelector('[data-cancel-request]')?.addEventListener('click',()=>cancelRequest(id));
}

async function refreshRequestStatus(id, silent = true) {
  try {
    const data = await api(`/api/emergency-requests/${id}/status`);
    renderRequestStatus(id, data.request, data.matched_bank, data.donor_alerts || []);
    if (!silent) showToast(`Request #${id}: ${(data.request.status||'pending').replaceAll('_',' ')}`);
    if (['fulfilled','cancelled','expired'].includes(data.request.status)) clearInterval(requestPollTimer);
  } catch(e) { if (!silent) showToast(e.message,true); }
}

async function cancelRequest(id) {
  if (!confirm(`Cancel this request? Any reserved ${demoMode ? 'demo' : 'registry'} units will be released.`)) return;
  try {
    const data = await api(`/api/emergency-requests/${id}/status`, {method:'PUT',body:JSON.stringify({status:'cancelled'})});
    clearInterval(requestPollTimer);
    renderRequestStatus(id, data.request, null, []);
    await refreshDashboard(); await loadBanks();
    showToast(`Request cancelled; reserved ${demoMode ? 'demo stock' : 'units'} were released.`);
  } catch(e) { showToast(e.message,true); }
}


$('#donor-form').addEventListener('submit',async event=>{
  event.preventDefault(); const button=$('#save-donor'); button.disabled=true;
  const payload={name:$('#donor-name').value.trim(),phone:$('#donor-phone').value.trim(),blood_type:$('#donor-blood').value,latitude:Number($('#donor-latitude').value),longitude:Number($('#donor-longitude').value),last_donation_date:$('#last-donation').value||null,opted_in_for_alerts:$('#donor-opt-in').checked};
  try { const existingId=localStorage.getItem(STORAGE_DONOR); let response; if(existingId){response=await api(`/api/donors/${encodeURIComponent(existingId)}/preferences`,{method:'PUT',body:JSON.stringify({opted_in_for_alerts:payload.opted_in_for_alerts})}); showToast('Alert preference updated.');} else {response=await api('/api/donors/register',{method:'POST',body:JSON.stringify(payload)}); localStorage.setItem(STORAGE_DONOR,response.donor.id); localStorage.setItem(STORAGE_DONOR_TOKEN,response.access_token); showToast('Donor profile saved. Welcome to the network.');} await loadDonorProfile(); await loadAlerts(); }
  catch(e){showToast(e.message,true);} finally{button.disabled=false;}
});
async function loadDonorProfile() {
  const id=localStorage.getItem(STORAGE_DONOR); if(!id)return;
  try {
    const data=await api(`/api/donors/${encodeURIComponent(id)}`); const donor=data.donor, eligibility=data.eligibility||{};
    $('#donor-card').classList.add('hidden'); $('#eligibility-box').classList.remove('hidden'); $('#log-donation').classList.remove('hidden'); $('#donor-form-title').textContent='Your donor profile';
    $('#donor-name').value=donor.name||''; $('#donor-blood').value=donor.blood_type||''; $('#donor-opt-in').checked=Boolean(donor.opted_in_for_alerts); $('#donor-name').disabled=true; $('#donor-phone').value=''; $('#donor-phone').placeholder='Saved privately'; $('#donor-phone').disabled=true; $('#donor-blood').disabled=true; $('#last-donation').value=donor.last_donation_date||''; $('#last-donation').disabled=true; $('#donor-latitude').value=''; $('#donor-latitude').placeholder='Saved privately'; $('#donor-longitude').value=''; $('#donor-longitude').placeholder='Saved privately'; $('#donor-latitude').disabled=true; $('#donor-longitude').disabled=true; $('#save-donor').innerHTML='Update alert preference <span>→</span>'; $('#donor-locate-button').classList.add('hidden');
    // The API intentionally omits private phone/location; don't refill or display them.
    if(eligibility.eligible){$('#eligibility-status').textContent='Eligible by 90-day reminder';$('#eligibility-date').textContent='You may be ready to donate';$('#eligibility-days').textContent='Please confirm eligibility with qualified medical staff.';$('#eligibility-progress').style.width='100%';}
    else {const days=Number(eligibility.days_remaining||0);$('#eligibility-status').textContent='Rest period reminder';$('#eligibility-date').textContent=`${days} day${days===1?'':'s'} remaining`;$('#eligibility-days').textContent=`Next reminder date: ${eligibility.next_eligible_date||'—'}`;$('#eligibility-progress').style.width=`${Math.max(2,Math.min(100,100-days/90*100))}%`;}
    const count=Number(data.impact?.total_donations||0);$('#donation-total').textContent=count;$('#lives-touched').textContent=count*3;
  } catch(e){localStorage.removeItem(STORAGE_DONOR); localStorage.removeItem(STORAGE_DONOR_TOKEN); ['donor-name','donor-phone','donor-blood','last-donation','donor-latitude','donor-longitude'].forEach(id=>$('#'+id).disabled=false); $('#donor-form-title').textContent='Join the donor network'; $('#save-donor').innerHTML='Save donor profile <span>→</span>'; $('#donor-locate-button').classList.remove('hidden'); $('#donor-card').classList.remove('hidden'); $('#eligibility-box').classList.add('hidden'); $('#log-donation').classList.add('hidden'); showToast('Saved donor profile could not be loaded. Register again if needed.',true);}
}
$('#log-donation').addEventListener('click',async()=>{
  const id=localStorage.getItem(STORAGE_DONOR); if(!id)return;
  if(!confirm('Log a self-reported donation for today? This updates your 90-day reminder only; it is not bank-verified.'))return;
  try {await api(`/api/donors/${encodeURIComponent(id)}/donations`,{method:'POST',body:JSON.stringify({})});showToast('Donation reminder updated.');await loadDonorProfile();}
  catch(e){showToast(e.message,true);}
});

async function loadAlerts() {
  const id=localStorage.getItem(STORAGE_DONOR); const host=$('#alerts-content');
  if(!id){host.innerHTML='<div class="panel empty-alert"><div class="empty-heart">♡</div><h2>Alerts appear here</h2><p>Register as a donor and opt in to see in-app alerts for your blood group.</p><button class="button button-primary" data-go="donor">Set up donor profile</button></div>';host.querySelector('[data-go]')?.addEventListener('click',()=>setView('donor'));return;}
  try {
    const [donorPayload,alertPayload]=await Promise.all([api(`/api/donors/${encodeURIComponent(id)}`),api(`/api/donor_alerts?donor_id=${encodeURIComponent(id)}`)]);
    if(!donorPayload.donor.opted_in_for_alerts){host.innerHTML='<div class="panel empty-alert"><div class="empty-heart">♡</div><h2>Alerts are switched off</h2><p>Update your donor profile and opt in to receive nearby in-app alerts.</p><button class="button button-primary" data-go="donor">Update preferences</button></div>';host.querySelector('[data-go]')?.addEventListener('click',()=>setView('donor'));return;}
    const alerts=alertPayload.alerts||[]; const active=alerts.filter(a=>a.status==='sent');
    const badge=$('#alert-badge');badge.textContent=active.length;badge.classList.toggle('hidden',!active.length);
    if(!alerts.length){host.innerHTML='<div class="panel empty-alert"><div class="empty-heart">♡</div><h2>No alerts right now</h2><p>When a compatible request needs the donor safety net, an in-app alert will show here.</p></div>';return;}
    host.innerHTML=alerts.map(alert=>{const req=alert.request||{};return `<article class="panel alert-card"><div class="alert-card-top"><span class="status-pill ${escapeHtml(alert.status)}">${escapeHtml(alert.status)}</span><span class="field-help">Alert #${escapeHtml(alert.id)}</span></div><h3>${escapeHtml(req.urgency||'medium')} request · ${escapeHtml(req.blood_type||'—')}</h3><p>${escapeHtml(req.units_required||'?')} units needed in a nearby area. Request #${escapeHtml(req.id||alert.emergency_request_id)}.</p><div class="alert-meta"><span>◉ ${escapeHtml(req.area||'Nearby area')}</span><span>Donor privacy protected</span></div>${alert.status==='sent'?`<div class="alert-buttons"><button class="button button-outline button-small" data-respond="${alert.id}" data-choice="declined">Can’t help</button><button class="button button-primary button-small" data-respond="${alert.id}" data-choice="accepted">I can help</button></div>`:''}</article>`;}).join('');
    $$('[data-respond]',host).forEach(btn=>btn.addEventListener('click',()=>respondToAlert(btn.dataset.respond,btn.dataset.choice,btn)));
  } catch(e){host.innerHTML=`<div class="panel empty-alert"><p>${escapeHtml(e.message)}</p></div>`;}
}
async function respondToAlert(id,choice,button) {
  button.disabled=true;
  try {await api(`/api/donor_alerts/${id}/respond`,{method:'POST',body:JSON.stringify({response:choice})});showToast(choice==='accepted'?'You accepted the request. The requester can see the match.':'Response recorded. Thank you.');await loadAlerts();await refreshDashboard();}
  catch(e){showToast(e.message,true);button.disabled=false;await loadAlerts();}
}

$('#update-stock').addEventListener('click',async()=>{
  const bankId=$('#stock-bank').value;if(!bankId){showToast('No bank is available.',true);return;}
  const units=Number($('#stock-units').value);if(!Number.isInteger(units)||units<0){showToast('Stock must be a non-negative whole number.',true);return;}
  try {await api(`/api/blood-banks/${bankId}/stock`,{method:'POST',body:JSON.stringify({blood_type:$('#stock-type').value,units_available:units})});$('#stock-message').textContent=demoMode?'Demo stock updated. Do not treat this as verified live inventory.':'Stock saved. Public matching uses this inventory only after the bank is verified.';showToast('Stock updated.');await loadBanks();await refreshDashboard();}
  catch(e){showToast(e.message,true);}
});

window.addEventListener('beforeinstallprompt',event=>{event.preventDefault();installPrompt=event;$('#install-button').classList.remove('hidden');});
$('#install-button').addEventListener('click',async()=>{if(!installPrompt)return;installPrompt.prompt();await installPrompt.userChoice;installPrompt=null;$('#install-button').classList.add('hidden');});
window.addEventListener('appinstalled',()=>showToast('BloodBridge added to your home screen.'));
if('serviceWorker' in navigator && location.protocol.startsWith('http')) navigator.serviceWorker.register('/service-worker.js').catch(()=>{});

activeRequestId = Number(localStorage.getItem('bloodbridge.demo.latestRequestId')) || null;
const initial = location.hash.slice(1); if(['home','request','donor','banks','alerts'].includes(initial)) setView(initial);
configureBankDashboard().then(()=>Promise.all([refreshDashboard(),loadBanks(),loadDonorProfile()])).then(()=>loadAlerts());
