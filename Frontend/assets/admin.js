(() => {
  'use strict';

  const TOKEN_KEY = 'bloodbridge_admin_session_v1';
  const $ = selector => document.querySelector(selector);
  const loginPanel = $('#admin-login-panel');
  const consolePanel = $('#admin-console');
  const notice = $('#admin-notice');
  const listings = $('#admin-listings');
  let token = sessionStorage.getItem(TOKEN_KEY) || '';

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, char => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[char]);
  }

  function showNotice(message, isError = false) {
    notice.textContent = message;
    notice.classList.remove('hidden');
    notice.setAttribute('role', isError ? 'alert' : 'status');
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (options.body) headers.set('Content-Type', 'application/json');
    if (token) headers.set('Authorization', `Bearer ${token}`);
    const response = await fetch(path, {...options, headers, cache: 'no-store'});
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.message || `Request failed (${response.status})`);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function clearSession() {
    token = '';
    sessionStorage.removeItem(TOKEN_KEY);
    consolePanel.classList.add('hidden');
    loginPanel.classList.remove('hidden');
    $('#admin-password').value = '';
  }

  function renderListings(rows) {
    if (!rows.length) {
      listings.innerHTML = '<p class="empty-state">No listings match this filter.</p>';
      return;
    }
    listings.innerHTML = rows.map(bank => {
      const approved = Boolean(bank.verified);
      const nextState = !approved;
      const stateLabel = approved ? 'App-approved listing' : 'Pending app review';
      const actionLabel = approved ? 'Revoke app approval' : 'Approve listing in app';
      const created = bank.created_at ? new Date(bank.created_at).toLocaleString() : 'Unknown';
      const phone = bank.contact_phone ? escapeHtml(bank.contact_phone) : 'Not provided';
      const coordinates = Number.isFinite(Number(bank.latitude)) && Number.isFinite(Number(bank.longitude))
        ? `${Number(bank.latitude).toFixed(4)}, ${Number(bank.longitude).toFixed(4)}` : 'Not provided';
      return `<article class="review-card">
        <h3>${escapeHtml(bank.name)}</h3>
        <p><strong>${stateLabel}</strong> · Listing ID ${escapeHtml(bank.id)}</p>
        <p class="review-meta">Submitted ${escapeHtml(created)}<br>Submitted contact: ${phone}<br>Submitted coordinates: ${escapeHtml(coordinates)}<br>These values are user-submitted and are not independently verified.</p>
        <form class="review-form" data-review-bank="${escapeHtml(bank.id)}" data-next-state="${nextState}">
          <div class="review-field"><label for="review-reason-${escapeHtml(bank.id)}">Reason (10–500 characters; no personal or clinical details)</label><input id="review-reason-${escapeHtml(bank.id)}" name="reason" minlength="10" maxlength="500" required></div>
          <div class="review-actions"><button class="button ${approved ? 'button-outline' : 'button-primary'}" type="submit">${actionLabel}</button><button class="button button-outline" type="button" data-audit-bank="${escapeHtml(bank.id)}">Approval history</button></div>
        </form>
        <div id="approval-history-${escapeHtml(bank.id)}" class="review-meta" aria-live="polite"></div>
      </article>`;
    }).join('');
  }

  async function loadListings() {
    listings.innerHTML = '<p class="empty-state">Loading app listings…</p>';
    try {
      const filter = encodeURIComponent($('#approval-filter').value);
      const payload = await api(`/api/admin/blood-banks?approval=${filter}`);
      renderListings(payload.blood_banks || []);
    } catch (error) {
      listings.innerHTML = `<p class="empty-state">${escapeHtml(error.message)}</p>`;
      if ([401, 403].includes(error.status)) clearSession();
    }
  }

  async function confirmAdminSession() {
    if (!token) return;
    try {
      const payload = await api('/api/auth/me');
      if (payload.user?.role !== 'admin') throw new Error('Administrator account required');
      loginPanel.classList.add('hidden');
      consolePanel.classList.remove('hidden');
      $('#admin-session-label').textContent = `Signed in as ${payload.user.email}. Approval is app-level only.`;
      await loadListings();
    } catch (error) {
      clearSession();
      showNotice(error.message, true);
    }
  }

  $('#admin-login-form').addEventListener('submit', async event => {
    event.preventDefault();
    const button = event.currentTarget.querySelector('button[type="submit"]');
    button.disabled = true;
    try {
      const result = await fetch('/api/auth/login', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, cache: 'no-store',
        body: JSON.stringify({email: $('#admin-email').value.trim(), password: $('#admin-password').value})
      });
      const payload = await result.json().catch(() => ({}));
      if (!result.ok) throw new Error(payload.message || 'Sign in failed');
      if (payload.user?.role !== 'admin') throw new Error('This account is not an administrator.');
      token = payload.access_token;
      sessionStorage.setItem(TOKEN_KEY, token);
      await confirmAdminSession();
    } catch (error) {
      showNotice(error.message, true);
    } finally {
      button.disabled = false;
    }
  });

  $('#admin-refresh').addEventListener('click', loadListings);
  $('#approval-filter').addEventListener('change', loadListings);
  $('#admin-signout').addEventListener('click', () => {
    clearSession();
    showNotice('Signed out.');
  });

  listings.addEventListener('submit', async event => {
    const form = event.target.closest('form[data-review-bank]');
    if (!form) return;
    event.preventDefault();
    const button = form.querySelector('button[type="submit"]');
    if (!window.confirm('Record this app-level listing approval change? This does not verify the organization or stock independently.')) return;
    button.disabled = true;
    try {
      const bankId = form.dataset.reviewBank;
      await api(`/api/admin/blood-banks/${encodeURIComponent(bankId)}/verify`, {
        method: 'POST',
        body: JSON.stringify({verified: form.dataset.nextState === 'true', reason: form.elements.reason.value.trim()})
      });
      showNotice('App-level approval state and audit event saved.');
      await loadListings();
    } catch (error) {
      showNotice(error.message, true);
    } finally {
      button.disabled = false;
    }
  });

  listings.addEventListener('click', async event => {
    const button = event.target.closest('button[data-audit-bank]');
    if (!button) return;
    button.disabled = true;
    const bankId = button.dataset.auditBank;
    const host = $(`#approval-history-${CSS.escape(bankId)}`);
    try {
      const payload = await api(`/api/admin/blood-banks/${encodeURIComponent(bankId)}/approval-events`);
      const events = payload.events || [];
      host.innerHTML = events.length
        ? `<strong>In-app approval history</strong>${events.map(item => `<p>${item.new_approved ? 'Approved' : 'Approval revoked'} · ${escapeHtml(new Date(item.created_at).toLocaleString())} · Admin account #${escapeHtml(item.actor_user_id ?? 'removed')} · ${escapeHtml(item.reason)}</p>`).join('')}`
        : '<p>No approval changes recorded.</p>';
    } catch (error) {
      host.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  confirmAdminSession();
})();
