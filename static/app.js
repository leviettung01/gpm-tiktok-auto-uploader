let currentPostMode = 'post_now';
let cachedProfiles = [];
let lastLogSignature = '';

function showToast(msg, isError = false) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = isError ? '#ef4444' : '#25f4ee';
  el.style.display = 'block';
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => {
    el.style.display = 'none';
  }, 3400);
}

function switchTab(tabId, btnEl) {
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
  document.getElementById(tabId).classList.add('active');
  if (btnEl) btnEl.classList.add('active');
}

function selectPostMode(mode) {
  currentPostMode = mode;
  document.querySelectorAll('input[name="postModeRadio"]').forEach(r => {
    r.checked = (r.value === mode);
  });
  document.getElementById('scheduleConfigBox').style.display = mode === 'schedule' ? 'block' : 'none';
  scanVideos();
}

function onScheduleModeChange() {
  const isHuman = document.getElementById('scheduleHumanSmart')?.checked;
  const isAuto = document.getElementById('scheduleAutoCheck')?.checked;
  const disableManual = isHuman || isAuto;
  document.getElementById('scheduleDate').disabled = disableManual;
  document.getElementById('scheduleTime').disabled = disableManual;
  document.getElementById('scheduleAutoCheck').disabled = !!isHuman;
  scanVideos();
}

function onAutoCaptionToggle() {
  const on = document.getElementById('autoGenerateCaption')?.checked;
  const ta = document.getElementById('captionText');
  if (ta) {
    ta.disabled = !!on;
    ta.placeholder = on
      ? 'Đang bật Tự động viết Caption & Hashtag riêng theo tên từng Sản phẩm trên TikTok Shop...'
      : 'Nhập mô tả sản phẩm và các hashtag...';
  }
}

function onDeleteToggle() {
  const delOn = document.getElementById('deleteAfterUpload')?.checked;
  const row = document.getElementById('moveUploadedRow');
  if (row) row.style.opacity = delOn ? '0.45' : '1';
}

function onSchedulePickerChange() {
  // Snap time input to 5-minute increments if user typed custom minute
  const tEl = document.getElementById('scheduleTime');
  if (tEl.value && tEl.value.includes(':')) {
    const [hh, mm] = tEl.value.split(':').map(n => parseInt(n, 10));
    if (!isNaN(hh) && !isNaN(mm) && mm % 5 !== 0) {
      const snapped = Math.min(55, Math.ceil(mm / 5) * 5);
      tEl.value = `${String(hh).padStart(2, '0')}:${String(snapped).padStart(2, '0')}`;
    }
  }
  scanVideos();
}

function toggleDisclosureSub() {
  const on = document.getElementById('contentDisclosure').checked;
  document.getElementById('disclosureSubBox').style.display = on ? 'block' : 'none';
}

function toggleAdvancedSettings() {
  const box = document.getElementById('advancedPostSettings');
  const btn = document.getElementById('btnToggleAdv');
  const hidden = box.style.display === 'none';
  box.style.display = hidden ? 'block' : 'none';
  btn.textContent = hidden ? 'Ẩn bớt ⌃' : 'Xem thêm ⌄';
}

function appendTag(tag) {
  const ta = document.getElementById('captionText');
  if (ta.value && !ta.value.endsWith(' ')) ta.value += ' ';
  ta.value += tag;
  ta.focus();
}

async function api(url, method = 'GET', body = null) {
  const opts = { method, headers: { 'Content-Type': 'application/json' } };
  if (body !== null) opts.body = JSON.stringify(body);
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || data.error || ('HTTP ' + res.status));
  }
  return data;
}

function collectSettingsFromUI() {
  const isHuman = document.getElementById('scheduleHumanSmart')?.checked;
  const isAuto = document.getElementById('scheduleAutoCheck')?.checked;
  const sDate = document.getElementById('scheduleDate').value;
  const sTime = document.getElementById('scheduleTime').value || '20:55';
  const schedMode = isHuman ? 'human_smart' : (isAuto ? 'auto' : 'custom');
  return {
    mcp_url: document.getElementById('mcpUrl').value.trim(),
    bearer_token: document.getElementById('bearerToken').value.trim(),
    default_profile_id: document.getElementById('profileSelect').value,
    video_folder: document.getElementById('videoFolder').value.trim(),
    v_limit: parseInt(document.getElementById('vLimit').value || '0', 10),
    post_mode: currentPostMode,
    schedule_mode: schedMode,
    schedule_date: sDate,
    schedule_time: sTime,
    schedule_start_time: schedMode === 'custom' ? `${sDate} ${sTime}` : 'AUTO',
    schedule_gap_minutes: parseInt(document.getElementById('scheduleGapMinutes').value || '60', 10),
    max_posts_per_day: parseInt(document.getElementById('maxPostsPerDay')?.value || '10', 10),
    group_by_product: document.getElementById('groupByProduct')?.checked !== false,
    auto_generate_caption: !!document.getElementById('autoGenerateCaption')?.checked,
    skip_missing_product: document.getElementById('skipMissingProduct')?.checked !== false,
    delete_after_upload: !!document.getElementById('deleteAfterUpload')?.checked,
    visibility: document.getElementById('visibilitySelect').value,
    high_quality: document.getElementById('highQuality').checked,
    allow_comment: document.getElementById('allowComment').checked,
    allow_reuse: document.getElementById('allowReuse').checked,
    content_disclosure: document.getElementById('contentDisclosure').checked,
    disclosure_your_brand: document.getElementById('disclosureYourBrand').checked,
    disclosure_branded: document.getElementById('disclosureBranded').checked,
    aigc_label: document.getElementById('aigcLabel').checked,
    audience_18_plus: document.getElementById('audience18Plus').checked,
    caption_text: document.getElementById('captionText').value,
    anti_bot_mode: document.getElementById('antiBotMode').checked,
    warmup_min_ms: parseInt(document.getElementById('warmupMinMs').value || '5000', 10),
    warmup_max_ms: parseInt(document.getElementById('warmupMaxMs').value || '12000', 10),
    action_delay_min_ms: parseInt(document.getElementById('actionDelayMinMs').value || '1200', 10),
    action_delay_max_ms: parseInt(document.getElementById('actionDelayMaxMs').value || '2800', 10),
    typing_delay_ms: parseInt(document.getElementById('typingDelayMs').value || '35', 10),
    post_delay_min_ms: parseInt(document.getElementById('postDelayMinMs').value || '15000', 10),
    post_delay_max_ms: parseInt(document.getElementById('postDelayMaxMs').value || '35000', 10),
    cookie_file: document.getElementById('cookieFile').value.trim(),
    use_cookie_login: document.getElementById('useCookieLogin').checked,
    auto_backup_cookie: document.getElementById('autoBackupCookie').checked,
    move_uploaded: document.getElementById('moveUploaded').checked,
    uploaded_folder: document.getElementById('uploadedFolder').value.trim(),
    close_browser_after: document.getElementById('closeBrowserAfter').checked,
    watch_interval_sec: parseInt(document.getElementById('watchIntervalSec').value || '60', 10),
  };
}

function applySettingsToUI(s) {
  document.getElementById('mcpUrl').value = s.mcp_url || '';
  document.getElementById('bearerToken').value = s.bearer_token || '';
  document.getElementById('videoFolder').value = s.video_folder || '';
  document.getElementById('vLimit').value = s.v_limit ?? 5;

  const todayIso = new Date().toISOString().slice(0, 10);
  document.getElementById('scheduleDate').value = s.schedule_date || todayIso;
  document.getElementById('scheduleTime').value = s.schedule_time || '20:55';
  const isHuman = (s.schedule_mode || 'human_smart') === 'human_smart';
  const isAuto = s.schedule_mode === 'auto';
  if (document.getElementById('scheduleHumanSmart')) document.getElementById('scheduleHumanSmart').checked = isHuman;
  document.getElementById('scheduleAutoCheck').checked = isAuto;
  document.getElementById('scheduleGapMinutes').value = s.schedule_gap_minutes ?? 60;
  if (document.getElementById('maxPostsPerDay')) document.getElementById('maxPostsPerDay').value = s.max_posts_per_day ?? 10;
  if (document.getElementById('groupByProduct')) document.getElementById('groupByProduct').checked = s.group_by_product !== false;
  if (document.getElementById('autoGenerateCaption')) document.getElementById('autoGenerateCaption').checked = !!s.auto_generate_caption;
  if (document.getElementById('skipMissingProduct')) document.getElementById('skipMissingProduct').checked = s.skip_missing_product !== false;
  if (document.getElementById('deleteAfterUpload')) document.getElementById('deleteAfterUpload').checked = !!s.delete_after_upload;
  onAutoCaptionToggle();
  onDeleteToggle();
  onScheduleModeChange();

  document.getElementById('visibilitySelect').value = s.visibility || 'Mọi người';
  document.getElementById('highQuality').checked = s.high_quality !== false;
  document.getElementById('allowComment').checked = s.allow_comment !== false;
  document.getElementById('allowReuse').checked = s.allow_reuse !== false;
  document.getElementById('contentDisclosure').checked = !!s.content_disclosure;
  document.getElementById('disclosureYourBrand').checked = s.disclosure_your_brand !== false;
  document.getElementById('disclosureBranded').checked = !!s.disclosure_branded;
  toggleDisclosureSub();
  document.getElementById('aigcLabel').checked = !!s.aigc_label;
  document.getElementById('audience18Plus').checked = !!s.audience_18_plus;

  document.getElementById('captionText').value = s.caption_text || '';
  document.getElementById('antiBotMode').checked = s.anti_bot_mode !== false;
  document.getElementById('warmupMinMs').value = s.warmup_min_ms ?? 5000;
  document.getElementById('warmupMaxMs').value = s.warmup_max_ms ?? 12000;
  document.getElementById('actionDelayMinMs').value = s.action_delay_min_ms ?? 1200;
  document.getElementById('actionDelayMaxMs').value = s.action_delay_max_ms ?? 2800;
  document.getElementById('typingDelayMs').value = s.typing_delay_ms ?? 35;
  document.getElementById('postDelayMinMs').value = s.post_delay_min_ms ?? 15000;
  document.getElementById('postDelayMaxMs').value = s.post_delay_max_ms ?? 35000;
  document.getElementById('cookieFile').value = s.cookie_file || '';
  document.getElementById('useCookieLogin').checked = !!s.use_cookie_login;
  document.getElementById('autoBackupCookie').checked = s.auto_backup_cookie !== false;
  document.getElementById('moveUploaded').checked = s.move_uploaded !== false;
  document.getElementById('uploadedFolder').value = s.uploaded_folder || '';
  document.getElementById('closeBrowserAfter').checked = !!s.close_browser_after;
  document.getElementById('watchIntervalSec').value = s.watch_interval_sec ?? 60;
  selectPostMode(s.post_mode || 'post_now');
}

async function saveGlobalConfig() {
  try {
    const settings = collectSettingsFromUI();
    await api('/api/config', 'POST', { settings });
    showToast('Đã lưu cấu hình thành công!');
    await checkGpmConnection(false);
    await loadProfiles();
  } catch (e) {
    showToast('Lỗi lưu cấu hình: ' + e.message, true);
  }
}

function resetSafeTiming() {
  document.getElementById('antiBotMode').checked = true;
  document.getElementById('warmupMinMs').value = 5000;
  document.getElementById('warmupMaxMs').value = 12000;
  document.getElementById('actionDelayMinMs').value = 1200;
  document.getElementById('actionDelayMaxMs').value = 2800;
  document.getElementById('typingDelayMs').value = 35;
  document.getElementById('postDelayMinMs').value = 15000;
  document.getElementById('postDelayMaxMs').value = 35000;
  showToast('Đã đặt lại bộ thời gian an toàn khuyến nghị!');
}

async function checkGpmConnection(notify = false) {
  const badge = document.getElementById('gpmBadge');
  const txt = document.getElementById('gpmBadgeText');
  try {
    const res = await api('/api/gpm/test', 'POST');
    badge.className = 'pill ok';
    txt.textContent = `GPM Login: Đã kết nối (${res.total_profiles} Profiles)`;
    if (notify) showToast(`Kết nối GPM Login thành công (${res.total_profiles} profiles)!`);
    return true;
  } catch (e) {
    badge.className = 'pill err';
    txt.textContent = 'GPM Login: Mất kết nối / Sai Token';
    if (notify) showToast('Lỗi kết nối GPM Login: ' + e.message, true);
    return false;
  }
}

async function loadProfiles(preferredId = null) {
  try {
    const q = document.getElementById('profileSearch')?.value || '';
    const res = await api('/api/gpm/profiles?search=' + encodeURIComponent(q));
    cachedProfiles = res.profiles || [];

    const sel = document.getElementById('profileSelect');
    const prev = preferredId || sel.value;
    sel.innerHTML = '';
    cachedProfiles.forEach(p => {
      const opt = document.createElement('option');
      opt.value = p.id;
      const proxyLabel = p.raw_proxy ? ` [Proxy: ${p.raw_proxy.slice(0, 22)}]` : ' [IP Gốc]';
      const runLabel = p.active_session ? ` 🟢 Port ${p.active_session.port}` : '';
      opt.textContent = `${p.name}${proxyLabel}${runLabel}`;
      sel.appendChild(opt);
    });
    if (prev && cachedProfiles.some(p => p.id === prev)) {
      sel.value = prev;
    }

    const tbody = document.getElementById('profilesTableBody');
    if (!cachedProfiles.length) {
      tbody.innerHTML = '<tr><td colspan="4" style="text-align:center;color:#64748b;padding:18px;">Chưa có Profile nào trong GPM Login.</td></tr>';
      return;
    }
    tbody.innerHTML = cachedProfiles.map(p => {
      const running = p.active_session
        ? `<span class="badge badge-green">Đang mở (Port ${p.active_session.port})</span>`
        : `<span class="badge badge-gray">Đang đóng</span>`;
      const safeProxy = (p.raw_proxy || '').replace(/"/g, '&quot;');
      return `
        <tr>
          <td>
            <div style="font-weight:700;color:#f8fafc;">${escapeHtml(p.name)}</div>
            <div style="font-size:11px;color:#64748b;">ID: ${p.id.slice(0, 12)}...</div>
          </td>
          <td>${running}</td>
          <td>
            <div class="input-group">
              <input type="text" id="proxy-${p.id}" value="${safeProxy}" placeholder="ip:port:user:pass hoặc socks5://..." />
              <button class="btn btn-sm btn-cyan" onclick="saveProfileProxy('${p.id}')">Lưu Proxy</button>
            </div>
          </td>
          <td>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button class="btn btn-sm btn-cyan" onclick="startProfile('${p.id}', 9222)">▶ Mở (9222)</button>
              <button class="btn btn-sm btn-danger" onclick="stopProfile('${p.id}')">⏹ Đóng</button>
              <button class="btn btn-sm" onclick="exportCookieFor('${p.id}')">🍪 Xuất Cookie</button>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  } catch (e) {
    console.warn('loadProfiles err:', e);
  }
}

function onProfileSelectChange() {
  const pid = document.getElementById('profileSelect').value;
  if (pid) {
    const snippet = document.getElementById('pySnippet');
    if (snippet) {
      snippet.textContent = snippet.textContent.replace(/"profile_id":\s*"[^"]*"/, `"profile_id": "${pid}"`);
    }
  }
}

async function createNewProfile() {
  const name = document.getElementById('newProfName').value.trim();
  const raw_proxy = document.getElementById('newProfProxy').value.trim();
  const note = document.getElementById('newProfNote').value.trim();
  if (!name) return showToast('Vui lòng nhập tên Profile mới!', true);
  try {
    await api('/api/gpm/profiles/create', 'POST', { name, raw_proxy, note });
    document.getElementById('newProfName').value = '';
    document.getElementById('newProfProxy').value = '';
    document.getElementById('newProfNote').value = '';
    showToast(`Đã tạo Profile "${name}" thành công!`);
    await loadProfiles();
    await checkGpmConnection(false);
  } catch (e) {
    showToast('Lỗi tạo Profile: ' + e.message, true);
  }
}

async function saveProfileProxy(profileId) {
  const inp = document.getElementById('proxy-' + profileId);
  const raw_proxy = inp ? inp.value.trim() : '';
  try {
    await api(`/api/gpm/profiles/${profileId}/proxy`, 'POST', { raw_proxy });
    showToast(raw_proxy ? 'Đã gắn & lưu Proxy cho Profile!' : 'Đã gỡ Proxy về mạng gốc!');
    await loadProfiles();
  } catch (e) {
    showToast('Lỗi cập nhật Proxy: ' + e.message, true);
  }
}

async function startProfile(profileId, port = null) {
  try {
    showToast('Đang khởi chạy trình duyệt GPM Login...');
    const res = await api(`/api/gpm/profiles/${profileId}/start`, 'POST', { remote_debugging_port: port });
    showToast(`Đã mở trình duyệt (Port: ${res.data?.remote_debugging_port || 'Auto'})!`);
    await loadProfiles();
  } catch (e) {
    showToast('Lỗi mở trình duyệt: ' + e.message, true);
  }
}

async function stopProfile(profileId) {
  try {
    await api(`/api/gpm/profiles/${profileId}/stop`, 'POST');
    showToast('Đã đóng trình duyệt!');
    await loadProfiles();
  } catch (e) {
    showToast('Lỗi đóng trình duyệt: ' + e.message, true);
  }
}

async function quickStartSelectedProfile() {
  const pid = document.getElementById('profileSelect').value;
  if (!pid) return showToast('Hãy chọn một Profile trước!', true);
  await startProfile(pid, 9222);
}

async function exportCookieFor(profileId) {
  const cookie_file = document.getElementById('cookieFile').value.trim() || `cookies_${profileId.slice(0, 8)}.json`;
  try {
    showToast('Đang kết nối trình duyệt để xuất Cookie...');
    const res = await api(`/api/gpm/profiles/${profileId}/cookies/export`, 'POST', { cookie_file });
    showToast(`Đã xuất ${res.count} cookies ra file!`);
  } catch (e) {
    showToast('Lỗi xuất Cookie: ' + e.message, true);
  }
}

async function quickExportCookie() {
  const pid = document.getElementById('profileSelect').value;
  if (!pid) return showToast('Hãy chọn Profile trước!', true);
  await exportCookieFor(pid);
}

async function quickImportCookie() {
  const pid = document.getElementById('profileSelect').value;
  const cookie_file = document.getElementById('cookieFile').value.trim();
  if (!pid || !cookie_file) return showToast('Hãy chọn Profile và đường dẫn file Cookie!', true);
  try {
    showToast('Đang nạp Cookie vào trình duyệt...');
    const res = await api(`/api/gpm/profiles/${pid}/cookies/import`, 'POST', { cookie_file });
    showToast(`Đã nạp thành công ${res.count} cookies và tải lại TikTok!`);
  } catch (e) {
    showToast('Lỗi nạp Cookie: ' + e.message, true);
  }
}

async function pickFolderInto(inputId, triggerScan = false) {
  try {
    const res = await api('/api/system/pick-folder');
    if (res.path) {
      document.getElementById(inputId).value = res.path;
      if (triggerScan) await scanVideos();
    }
  } catch (e) {
    showToast('Không thể mở hộp thoại chọn thư mục: ' + e.message, true);
  }
}

async function pickFileInto(inputId) {
  try {
    const res = await api('/api/system/pick-file');
    if (res.path) {
      document.getElementById(inputId).value = res.path;
    }
  } catch (e) {
    showToast('Không thể mở hộp thoại chọn file: ' + e.message, true);
  }
}

async function scanVideos() {
  const s = collectSettingsFromUI();
  const badge = document.getElementById('scanSummaryBadge');
  const tbody = document.getElementById('videoPreviewBody');

  if (!s.video_folder) return;
  try {
    const res = await api('/api/videos/scan', 'POST', {
      video_folder: s.video_folder,
      v_limit: s.v_limit,
      post_mode: s.post_mode,
      schedule_mode: s.schedule_mode,
      schedule_date: s.schedule_date,
      schedule_time: s.schedule_time,
      schedule_start_time: s.schedule_start_time,
      schedule_gap_minutes: s.schedule_gap_minutes,
      max_posts_per_day: s.max_posts_per_day,
      group_by_product: s.group_by_product,
    });
    if (!res.ok) {
      badge.className = 'badge badge-pink';
      badge.textContent = 'Thư mục không tồn tại';
      tbody.innerHTML = `<tr><td colspan="5" style="text-align:center;color:#f87171;padding:16px;">${escapeHtml(res.error)}</td></tr>`;
      return;
    }
    badge.className = 'badge badge-green';
    badge.textContent = `Tổng ${res.total_in_folder} video • Sẽ xử lý: ${res.selected_count}`;

    if (!res.videos.length) {
      tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:#64748b;padding:16px;">Thư mục hiện chưa có file .mp4 nào.</td></tr>';
      return;
    }

    const modeLabel = currentPostMode === 'draft' ? 'Lưu bản nháp' : 'Đăng ngay';
    tbody.innerHTML = res.videos.map(v => {
      const pidCell = v.product_id
        ? `<a href="${v.pdp_url}" target="_blank" style="color:#25f4ee;text-decoration:none;font-weight:600;">${v.product_id} ↗</a>`
        : `<span style="color:#94a3b8;">Không gắn SP</span>`;
      const timeCell = currentPostMode === 'schedule'
        ? `<span class="badge badge-cyan">📅 ${v.schedule_preview}</span>`
        : `<span class="badge badge-gray">${modeLabel}</span>`;
      return `
        <tr>
          <td>${v.index}</td>
          <td title="${escapeHtml(v.path)}" style="max-width:240px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(v.name)}</td>
          <td>${v.size_mb}</td>
          <td>${pidCell}</td>
          <td>${timeCell}</td>
        </tr>
      `;
    }).join('');
  } catch (e) {
    console.warn('scanVideos err:', e);
  }
}

async function startUploadJob() {
  const s = collectSettingsFromUI();
  if (!s.default_profile_id) {
    return showToast('Vui lòng chọn Profile GPM Login cần đăng video!', true);
  }
  if (!s.video_folder) {
    return showToast('Vui lòng nhập đường dẫn thư mục chứa video!', true);
  }
  if (s.content_disclosure && !s.disclosure_your_brand && !s.disclosure_branded) {
    return showToast('Khi bật Khai báo nội dung, phải tick chọn ít nhất Thương hiệu của bạn hoặc Nội dung được tài trợ!', true);
  }
  try {
    await api('/api/jobs/start', 'POST', {
      profile_id: s.default_profile_id,
      video_folder: s.video_folder,
      v_limit: s.v_limit,
      post_mode: s.post_mode,
      schedule_mode: s.schedule_mode,
      schedule_date: s.schedule_date,
      schedule_time: s.schedule_time,
      schedule_start_time: s.schedule_start_time,
      schedule_gap_minutes: s.schedule_gap_minutes,
      max_posts_per_day: s.max_posts_per_day,
      group_by_product: s.group_by_product,
      auto_generate_caption: s.auto_generate_caption,
      skip_missing_product: s.skip_missing_product,
      delete_after_upload: s.delete_after_upload,
      visibility: s.visibility,
      high_quality: s.high_quality,
      allow_comment: s.allow_comment,
      allow_reuse: s.allow_reuse,
      content_disclosure: s.content_disclosure,
      disclosure_your_brand: s.disclosure_your_brand,
      disclosure_branded: s.disclosure_branded,
      aigc_label: s.aigc_label,
      audience_18_plus: s.audience_18_plus,
      caption_text: s.caption_text,
      anti_bot_mode: s.anti_bot_mode,
      warmup_min_ms: s.warmup_min_ms,
      warmup_max_ms: s.warmup_max_ms,
      action_delay_min_ms: s.action_delay_min_ms,
      action_delay_max_ms: s.action_delay_max_ms,
      typing_delay_ms: s.typing_delay_ms,
      post_delay_min_ms: s.post_delay_min_ms,
      post_delay_max_ms: s.post_delay_max_ms,
      cookie_file: s.cookie_file,
      use_cookie_login: s.use_cookie_login,
      auto_backup_cookie: s.auto_backup_cookie,
      move_uploaded: s.move_uploaded,
      uploaded_folder: s.uploaded_folder,
      close_browser_after: s.close_browser_after,
    });
    showToast('🚀 Đã bắt đầu phiên chạy Auto Upload!');
    pollJobState();
  } catch (e) {
    showToast('Không thể bắt đầu: ' + e.message, true);
  }
}

async function stopUploadJob() {
  try {
    await api('/api/jobs/stop', 'POST');
    showToast('Đã gửi lệnh dừng tiến trình!');
  } catch (e) {
    showToast('Lỗi dừng: ' + e.message, true);
  }
}

async function clearLogs() {
  await api('/api/logs/clear', 'POST');
  document.getElementById('logConsole').innerHTML = '';
}

async function setWatchFolder(enabled) {
  const interval_sec = parseInt(document.getElementById('watchIntervalSec').value || '60', 10);
  const profile_id = document.getElementById('profileSelect').value;
  if (enabled && !profile_id) {
    return showToast('Hãy chọn Profile mặc định ở Tab 1 trước khi bật Watch Folder!', true);
  }
  try {
    await api('/api/watch/toggle', 'POST', { enabled, interval_sec, profile_id });
    showToast(enabled ? '👁️ Đã BẬT tự động canh thư mục video mới!' : 'Đã tắt Watch Folder.');
    pollJobState();
  } catch (e) {
    showToast('Lỗi Watch Folder: ' + e.message, true);
  }
}

function copySnippet(id) {
  const txt = document.getElementById(id).textContent;
  navigator.clipboard.writeText(txt);
  showToast('📋 Đã copy đoạn cấu hình vào Clipboard!');
}

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

async function pollJobState() {
  try {
    const res = await api('/api/jobs/state');
    const j = res.job;

    const statusBadge = document.getElementById('jobStatusBadge');
    const statusMap = {
      idle: ['Sẵn sàng', 'badge-gray'],
      running: ['Đang chạy Auto...', 'badge-cyan'],
      completed: ['Hoàn tất', 'badge-green'],
      stopped: ['Đã dừng', 'badge-pink'],
      error: ['Có lỗi', 'badge-pink'],
    };
    const [stText, stCls] = statusMap[j.status] || ['Sẵn sàng', 'badge-gray'];
    statusBadge.textContent = res.queue_size > 0 ? `${stText} (Hàng đợi: ${res.queue_size})` : stText;
    statusBadge.className = 'badge ' + stCls;

    document.getElementById('btnStartJob').disabled = j.status === 'running';
    document.getElementById('btnStopJob').disabled = j.status !== 'running';

    document.getElementById('progressText').textContent = j.status_text || 'Sẵn sàng';
    document.getElementById('progressCount').textContent = `${j.current || 0} / ${j.total || 0}`;
    const pct = j.total > 0 ? Math.min(100, Math.round((j.current / j.total) * 100)) : 0;
    document.getElementById('progressFill').style.width = pct + '%';

    const wb = document.getElementById('watchBadge');
    const wbt = document.getElementById('watchBadgeText');
    if (res.watch_enabled) {
      wb.className = 'pill watch-on';
      wbt.textContent = 'Watch Folder: ĐANG BẬT';
    } else {
      wb.className = 'pill';
      wbt.textContent = 'Watch Folder: TẮT';
    }

    const logs = res.logs || [];
    const sig = logs.length ? `${logs.length}-${logs[logs.length - 1].time}-${logs[logs.length - 1].message}` : '0';
    if (sig !== lastLogSignature) {
      lastLogSignature = sig;
      const box = document.getElementById('logConsole');
      box.innerHTML = logs.map(l => `
        <div class="log-line log-${l.level}">
          <span class="log-time">[${l.time}]</span>${escapeHtml(l.message)}
        </div>
      `).join('');
      box.scrollTop = box.scrollHeight;
    }

    const hist = res.history || [];
    const hbody = document.getElementById('historyBody');
    if (hist.length) {
      hbody.innerHTML = hist.map(h => `
        <tr>
          <td>${escapeHtml(h.time)}</td>
          <td><span class="badge badge-gray">${escapeHtml(h.mode)}</span></td>
          <td><span class="badge ${h.failed ? 'badge-pink' : 'badge-green'}">Thành công ${h.succeeded}/${h.total}</span></td>
        </tr>
      `).join('');
    }
  } catch (e) {
    // ignore transient poll errors
  }
}

async function initApp() {
  try {
    const cfgRes = await api('/api/config');
    const s = cfgRes.settings || {};
    applySettingsToUI(s);
    await checkGpmConnection(false);
    await loadProfiles(s.default_profile_id);
    onProfileSelectChange();
    await scanVideos();
    await pollJobState();
    setInterval(pollJobState, 1500);
  } catch (e) {
    showToast('Lỗi khởi tạo ứng dụng: ' + e.message, true);
  }
}

window.addEventListener('DOMContentLoaded', initApp);
