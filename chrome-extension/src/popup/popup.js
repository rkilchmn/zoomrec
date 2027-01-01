/**
 * Popup UI — queries content script + background for discovered videos
 * and iframes, renders the list, and manages downloads including
 * stream assembly with pause/resume.
 */

import {
  formatBytes, qualityLabel, extFromUrl, extFromMime, filenameFromUrl,
  formatDuration, formatBitrate, estimateBitrate, estimateSize,
  formatResolution, shortCodec,
} from '../utils/formats.js';
import { loadZoomrecSettings } from '../utils/secure_store.js';

// ── DOM refs ────────────────────────────────────────────────────────

const listEl = document.getElementById('video-list');
const iframeSection = document.getElementById('iframe-section');
const iframeListEl = document.getElementById('iframe-list');
const emptyEl = document.getElementById('empty-state');
const statusEl = document.getElementById('status');
const btnSettings = document.getElementById('btn-settings');
const btnRescan = document.getElementById('btn-rescan');

/** @type {Map<number, HTMLElement>} downloadId → progress DOM elements */
const progressElements = new Map();

/** @type {Map<string, HTMLElement>} jobId → stream progress DOM elements */
const streamProgressElements = new Map();

// ── Init ────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  loadVideos();
  btnSettings.addEventListener('click', () => chrome.runtime.openOptionsPage());
  btnRescan.addEventListener('click', loadVideos);
});

// Listen for progress updates from the service worker.
chrome.runtime.onMessage.addListener((msg) => {
  if (msg.action === 'downloadProgress') updateProgress(msg);
  if (msg.action === 'streamProgress') updateStreamProgress(msg);
});

// ── Load & merge videos ─────────────────────────────────────────────

async function loadVideos() {
  statusEl.textContent = 'Scanning page\u2026';
  listEl.innerHTML = '';
  iframeListEl.innerHTML = '';
  iframeSection.classList.add('hidden');
  emptyEl.classList.add('hidden');

  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) {
    showEmpty('Cannot access this page.');
    return;
  }

  // Gather from content script, network interception, and iframes.
  const [contentResult, networkResult, referrerResult] = await Promise.allSettled([
    chrome.tabs.sendMessage(tab.id, { action: 'getVideos' }),
    chrome.runtime.sendMessage({ action: 'getNetworkVideos', tabId: tab.id }),
    chrome.runtime.sendMessage({ action: 'getVideoReferrers', tabId: tab.id }),
  ]);

  const contentVideos = contentResult.status === 'fulfilled' ? contentResult.value?.videos || [] : [];
  const contentIframes = contentResult.status === 'fulfilled' ? contentResult.value?.iframes || [] : [];
  const networkVideos = networkResult.status === 'fulfilled' ? networkResult.value?.videos || [] : [];
  const networkReferrers = referrerResult.status === 'fulfilled' ? referrerResult.value?.referrers || {} : {};

  // Filter out sub-resources (variant playlists, init segments) that
  // are children of a master manifest — they clutter the UI.
  const SUB_RE = /\/(index|chunklist|media|segment|init|initSection)\d*\.(m3u8|m4i|m4s)(\?|#|$)/i;

  // Skip direct download entries that are individual files rather than
  // playable stream manifests (e.g. GUID-named MP4 segment files).
  // These are typically CDN segment files whose URLs end with a UUID.
  const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.mp4$/i;

  // Deduplicate direct videos by URL, merging fields from both sources:
  // the content script knows dimensions/poster/duration, network
  // interception knows Content-Length size and Content-Type codecs.
  const byUrl = new Map();
  for (const v of [...contentVideos, ...networkVideos]) {
    if (SUB_RE.test(v.url)) continue; // skip sub-resources
    if (UUID_RE.test(v.url)) continue; // skip GUID-named direct downloads
    const kept = byUrl.get(v.url);
    if (!kept) {
      byUrl.set(v.url, v);
      continue;
    }
    for (const f of ['size', 'codecs', 'width', 'height', 'duration', 'poster', 'mime']) {
      if ((kept[f] == null || kept[f] === '') && v[f] != null && v[f] !== '') kept[f] = v[f];
    }
    if (v.type === 'stream') kept.type = 'stream';
  }
  const seen = new Set(byUrl.keys());
  const directVideos = [...byUrl.values()];

  // Deduplicate iframes, merge network referrers
  const iframeSeen = new Set();
  const iframes = [];
  for (const iframe of contentIframes) {
    if (iframeSeen.has(iframe.url)) continue;
    iframeSeen.add(iframe.url);
    // Don't show iframes whose URL we already have as a direct video
    if (!seen.has(iframe.url)) {
      // Merge network referrer if available for this video ID
      if (iframe.videoId && networkReferrers[iframe.videoId]) {
        iframe.networkReferrer = networkReferrers[iframe.videoId];
      }
      iframes.push(iframe);
    }
  }

  const totalCount = directVideos.length + iframes.length;

  if (totalCount === 0) {
    showEmpty();
    return;
  }

  // Status
  const parts = [];
  if (directVideos.length > 0) parts.push(`${directVideos.length} video${directVideos.length > 1 ? 's' : ''}`);
  if (iframes.length > 0) parts.push(`${iframes.length} embedded stream${iframes.length > 1 ? 's' : ''}`);
  statusEl.textContent = parts.join(', ') + ' found';

  // Render direct videos
  directVideos.forEach((video, idx) => renderVideoItem(video, idx, tab.id));

  // Render iframe embeds
  if (iframes.length > 0) {
    iframeSection.classList.remove('hidden');
    iframes.forEach((iframe, idx) => renderIframeItem(iframe, idx, tab.id));
  }
}

function showEmpty(msg) {
  statusEl.textContent = msg || 'No videos detected';
  emptyEl.classList.remove('hidden');
}

// ── Render a direct video card ──────────────────────────────────────

function renderVideoItem(video, idx, tabId) {
  const li = document.createElement('li');
  li.className = 'video-item';

  const isPending = video.type === 'pending';
  const ext = isPending ? '' : (extFromUrl(video.url) || extFromMime(video.mime) || 'mp4');
  const quality = qualityLabel(video.width, video.height);
  const title = video.title || (isPending ? 'Video (not yet playing)' : filenameFromUrl(video.url, ext));
  const isHls = ext === 'm3u8';
  const isDash = ext === 'mpd';
  const isStream = isHls || isDash;
  // Stream "size" from Content-Length is just the playlist text — only
  // show real file sizes for direct downloads.
  const size = !isStream && video.size ? formatBytes(video.size) : '';
  const resolution = formatResolution(video.width, video.height);
  const duration = formatDuration(video.duration);
  const bitrate = !isStream
    ? formatBitrate(estimateBitrate(video.size, video.duration))
    : null;
  const codec = shortCodec(video.codecs)
    || shortCodec((video.mime || '').match(/codecs=["']?([^"';]+)/i)?.[1]);
  const itemId = `vid-${idx}`;

  if (isStream) li.classList.add('stream-item');

  // Thumbnail
  let thumbHtml;
  if (video.poster) {
    thumbHtml = `<img class="video-thumb" src="${escapeAttr(video.poster)}" alt="">`;
  } else {
    thumbHtml = `<div class="video-thumb-placeholder">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
           stroke-width="2"><polygon points="5 3 19 12 5 21 5 3"/></svg>
    </div>`;
  }

  // Meta badges
  let metaHtml = '';
  if (isPending) {
    metaHtml = '<span class="badge badge-stream">PENDING</span>';
  } else {
    metaHtml = `<span class="badge">${escapeHtml(ext.toUpperCase())}</span>`;
    if (isStream) metaHtml += '<span class="badge badge-stream">STREAM</span>';
  }
  if (quality) metaHtml += `<span>${escapeHtml(quality)}</span>`;
  if (resolution && resolution !== quality) metaHtml += `<span class="badge badge-attr" title="Resolution">${escapeHtml(resolution)}</span>`;
  if (duration) metaHtml += `<span class="badge badge-attr" title="Duration">${escapeHtml(duration)}</span>`;
  if (size) metaHtml += `<span class="badge badge-attr" title="File size">${escapeHtml(size)}</span>`;
  if (bitrate) metaHtml += `<span class="badge badge-attr" title="Average bitrate">${escapeHtml(bitrate)}</span>`;
  if (codec) metaHtml += `<span class="badge badge-attr" title="Codec">${escapeHtml(codec)}</span>`;

  li.innerHTML = `
    <div class="video-info">
      ${thumbHtml}
      <div class="video-details">
        <div class="video-title" title="${escapeAttr(title)}">${escapeHtml(truncate(title, 50))}</div>
        <div class="video-meta">${metaHtml}</div>
      </div>
    </div>
    <div class="video-actions" id="actions-${itemId}">
      ${isPending ? `
        <span class="progress-text">Play the video, then rescan</span>
      ` : `
        ${isStream ? `<select class="quality-select" id="quality-${itemId}"><option>Loading&hellip;</option></select>` : ''}
        <button type="button" class="btn btn-primary btn-download" data-item-id="${itemId}">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
               stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
            <polyline points="7 10 12 15 17 10"/>
            <line x1="12" y1="15" x2="12" y2="3"/>
          </svg>
          Download
        </button>
      `}
    </div>
    <div class="progress-wrap" id="progress-${itemId}">
      <div class="progress-bar"><div class="progress-bar-fill" id="fill-${itemId}"></div></div>
      <div class="progress-row">
        <div class="progress-text" id="ptext-${itemId}"></div>
        <div class="progress-controls" id="pctrl-${itemId}"></div>
      </div>
    </div>
  `;

  listEl.appendChild(li);

  // Pending videos have no download action
  if (isPending) return;

  // Expand stream qualities
  if (isHls) expandHlsQualities(video, itemId, tabId);
  if (isDash) expandDashQualities(video, itemId, tabId);

  // Download button
  const btn = li.querySelector('.btn-download');
  if (!btn) return;
  btn.addEventListener('click', () => {
    if (isStream) {
      onStreamDownload(video, itemId, tabId, isDash ? 'dash' : 'hls');
    } else {
      onDirectDownload(video, itemId, tabId);
    }
  });
}

// ── Render an iframe embed card ─────────────────────────────────────

function renderIframeItem(iframe, idx, tabId) {
  const li = document.createElement('li');
  li.className = 'video-item stream-item';
  const itemId = `iframe-${idx}`;

  const title = iframe.title || iframe.platform || 'Embedded Video';

  // Check if we have video ID and referrer info
  const hasVideoId = iframe.videoId && iframe.videoIdPlatform;
  const referrer = primaryReferrer(iframe);
  const networkReferrer = iframe.networkReferrer || null;
  const showNetworkReferrer = networkReferrer && networkReferrer !== referrer;

  li.innerHTML = `
    <div class="video-info">
      <div class="video-thumb-placeholder">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <rect x="2" y="3" width="20" height="14" rx="2" ry="2"/>
          <line x1="8" y1="21" x2="16" y2="21"/>
          <line x1="12" y1="17" x2="12" y2="21"/>
        </svg>
      </div>
      <div class="video-details">
        <div class="video-title" title="${escapeAttr(title)}">${escapeHtml(truncate(title, 50))}</div>
        <div class="video-meta">
          <span class="badge badge-iframe">IFRAME</span>
          <span class="badge badge-stream">STREAM</span>
          <span>${escapeHtml(iframe.platform || '')}</span>
          ${iframe.confidence === 'high' ? '' : '<span>(possible)</span>'}
          ${hasVideoId ? `<span class="badge" title="${escapeAttr(iframe.videoIdPlatform + ' video ID')}">ID: ${escapeHtml(iframe.videoId)}</span>` : ''}
        </div>
      </div>
    </div>
    <div class="video-actions" id="actions-${itemId}">
      <button type="button" class="btn btn-resolve" data-item-id="${itemId}">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
             stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="11" cy="11" r="8"/>
          <line x1="21" y1="21" x2="16.65" y2="16.65"/>
        </svg>
        Resolve Stream
      </button>
    </div>
    ${hasVideoId ? `
      <div class="iframe-extra-actions">
        <div class="referrer-row">
          <div class="referrer-label">Referrer:</div>
          <div class="referrer-url" data-referrer="${escapeHtml(referrer)}">${escapeHtml(referrer)}</div>
          ${showNetworkReferrer ? `<div class="referrer-label network-label">Network referrer (actual header):</div><div class="referrer-url network-url">${escapeHtml(networkReferrer)}</div>` : ''}
        </div>
        <div class="btn-row">
          <button type="button" class="btn btn-sm btn-secondary copy-referrer" data-referrer="${escapeHtml(referrer)}">Copy Referrer</button>
        </div>
        <div class="schedule-row">
          <input type="datetime-local" class="schedule-input" aria-label="Download scheduled for">
          <button type="button" class="btn btn-sm btn-primary create-event-btn">Create Video Download Event</button>
        </div>
        <div class="copy-feedback"></div>
      </div>
    ` : ''}
    <div class="progress-wrap" id="progress-${itemId}">
      <div class="progress-bar"><div class="progress-bar-fill" id="fill-${itemId}"></div></div>
      <div class="progress-row">
        <div class="progress-text" id="ptext-${itemId}"></div>
        <div class="progress-controls" id="pctrl-${itemId}"></div>
      </div>
    </div>
  `;

  iframeListEl.appendChild(li);

  // Resolve button
  const btn = li.querySelector('.btn-resolve');
  btn.addEventListener('click', () => onResolveIframe(iframe, itemId, tabId, li));

  // Video ID copy buttons
  if (hasVideoId) {
    li.querySelector('.copy-referrer')?.addEventListener('click', async (e) => {
      await copyToClipboard(e.target.dataset.referrer);
      showFeedback(e.target, 'Referrer copied!');
    });
    const scheduleInput = li.querySelector('.schedule-input');
    if (scheduleInput) scheduleInput.value = localInputValue(new Date());
    li.querySelector('.create-event-btn')?.addEventListener('click', (e) => createVideoDownloadEvent(iframe, li, e.currentTarget));
  }
}

// ── Iframe resolution ───────────────────────────────────────────────

async function onResolveIframe(iframe, itemId, tabId, li) {
  const actionsEl = document.getElementById(`actions-${itemId}`);
  const btn = actionsEl.querySelector('.btn-resolve');
  btn.disabled = true;
  btn.textContent = 'Resolving\u2026';

  try {
    const result = await chrome.runtime.sendMessage({
      action: 'resolveIframe',
      url: iframe.url,
      tabId,
    });

    if (result.error) throw new Error(result.error);

    if (result.manifests.length === 0) {
      btn.textContent = 'No streams found';
      btn.disabled = true;
      return;
    }

    // Success — replace resolve button with quality selector + download
    const manifestUrl = result.manifests[0];
    const isHls = /\.m3u8/i.test(manifestUrl);
    const isDash = /\.mpd/i.test(manifestUrl);

    actionsEl.innerHTML = `
      <select class="quality-select" id="quality-${itemId}"><option>Loading&hellip;</option></select>
      <button type="button" class="btn btn-primary btn-download" data-item-id="${itemId}">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
             stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
          <polyline points="7 10 12 15 17 10"/>
          <line x1="12" y1="15" x2="12" y2="3"/>
        </svg>
        Download
      </button>
    `;

    // Store manifest and auth info on the iframe object for download
    iframe._resolvedManifest = manifestUrl;
    iframe._authHeaders = result.authHeaders || {};
    iframe._streamType = isDash ? 'dash' : 'hls';

    // Expand qualities
    const videoProxy = { url: manifestUrl, _authHeaders: result.authHeaders };
    if (isHls) await expandHlsQualities(videoProxy, itemId, tabId);
    if (isDash) await expandDashQualities(videoProxy, itemId, tabId);

    // Bind download button
    const dlBtn = actionsEl.querySelector('.btn-download');
    dlBtn.addEventListener('click', () => {
      onStreamDownload(
        { url: manifestUrl, title: iframe.title, _authHeaders: result.authHeaders },
        itemId, tabId, iframe._streamType,
      );
    });

  } catch (err) {
    btn.textContent = 'Failed';
    btn.disabled = true;
    const text = document.getElementById(`ptext-${itemId}`);
    if (text) text.textContent = err.message;
  }
}

// ── Stream attribute helpers ─────────────────────────────────────────

/** Append attribute chips (duration, resolution, …) to a card's meta line. */
function appendMetaBadges(selectEl, texts) {
  const metaEl = selectEl.closest('.video-item')?.querySelector('.video-meta');
  if (!metaEl) return;
  for (const t of texts) {
    if (!t) continue;
    if ([...metaEl.children].some(c => c.textContent === t)) continue;
    const span = document.createElement('span');
    span.className = 'badge badge-attr';
    span.textContent = t;
    metaEl.appendChild(span);
  }
}

/** Card-meta chips describing one variant/representation (usually the top one). */
function topVariantBadges(v, durationSec) {
  const est = estimateSize(v.averageBandwidth || v.bandwidth, durationSec);
  return [
    formatDuration(durationSec),
    formatResolution(v.width, v.height),
    formatBitrate(v.averageBandwidth || v.bandwidth),
    est ? `~${formatBytes(est)}` : null,
    shortCodec(v.codecs),
  ];
}

/**
 * One quality-dropdown line from whatever attributes the manifest declares,
 * e.g. "1080p · 1920×1080 · 4.5 Mbps · ~312 MB · H.264".
 * Works for both HLS variants and DASH representations.
 */
function variantOptionText(v, durationSec) {
  const parts = [v.label || 'Unknown'];
  const res = formatResolution(v.width, v.height);
  if (res) parts.push(res);
  const bitrate = formatBitrate(v.averageBandwidth || v.bandwidth);
  if (bitrate) parts.push(bitrate);
  if (v.frameRate) parts.push(`${v.frameRate}fps`);
  const est = estimateSize(v.averageBandwidth || v.bandwidth, durationSec);
  if (est) parts.push(`~${formatBytes(est)}`);
  const codec = shortCodec(v.codecs);
  if (codec) parts.push(codec);
  return parts.join(' · ');
}

// ── HLS quality dropdown ────────────────────────────────────────────

async function expandHlsQualities(video, itemId, tabId) {
  const select = document.getElementById(`quality-${itemId}`);
  if (!select) return;

  try {
    const result = await chrome.runtime.sendMessage({
      action: 'expandHls',
      url: video.url,
      authHeaders: video._authHeaders || {},
      tabId,
    });

    const variants = result?.variants || [];

    // Store auth headers returned by the service worker (built from cookies)
    // so the download handler can forward them to downloadStream
    if (result?.authHeaders) {
      video._authHeaders = result.authHeaders;
    }

    // Encrypted badge
    if (result?.encrypted) {
      const metaEl = select.closest('.video-item')?.querySelector('.video-meta');
      if (metaEl && !metaEl.querySelector('.badge-encrypted')) {
        metaEl.insertAdjacentHTML('beforeend', '<span class="badge badge-encrypted">AES-128</span>');
      }
    }

    const durationText = formatDuration(result?.totalDuration);

    if (variants.length <= 1) {
      // No dropdown, but still surface what the manifest declares.
      const only = variants[0];
      appendMetaBadges(select, only ? topVariantBadges(only, result?.totalDuration) : [durationText]);
      select.remove();
      return;
    }
    // Card shows the top variant's attributes; dropdown lists every variant.
    appendMetaBadges(select, topVariantBadges(variants[0], result?.totalDuration));

    select.innerHTML = '';
    for (const v of variants) {
      const opt = document.createElement('option');
      opt.value = v.url;
      opt.textContent = variantOptionText(v, result?.totalDuration);
      select.appendChild(opt);
    }
  } catch {
    select.innerHTML = '<option>Quality unavailable</option>';
  }
}

// ── DASH quality dropdown ───────────────────────────────────────────

async function expandDashQualities(video, itemId, tabId) {
  const select = document.getElementById(`quality-${itemId}`);
  if (!select) return;

  try {
    const result = await chrome.runtime.sendMessage({
      action: 'expandDash',
      url: video.url,
      authHeaders: video._authHeaders || {},
      tabId,
    });

    // Store auth headers returned by the service worker
    if (result?.authHeaders) {
      video._authHeaders = result.authHeaders;
    }

    const reps = result?.video || [];
    const durationText = formatDuration(result?.duration);

    if (reps.length <= 1) {
      const only = reps[0];
      appendMetaBadges(select, only ? topVariantBadges(only, result?.duration) : [durationText]);
      select.remove();
      return;
    }
    appendMetaBadges(select, topVariantBadges(reps[0], result?.duration));

    select.innerHTML = '';
    for (const r of reps) {
      const opt = document.createElement('option');
      opt.value = r.id;
      opt.dataset.url = video.url; // MPD URL
      opt.textContent = variantOptionText(r, result?.duration);
      select.appendChild(opt);
    }
  } catch {
    select.innerHTML = '<option>Quality unavailable</option>';
  }
}

// ── Direct download handler ─────────────────────────────────────────

async function onDirectDownload(video, itemId, tabId) {
  const btn = document.querySelector(`[data-item-id="${itemId}"]`);
  if (!btn || btn.disabled) return;

  btn.disabled = true;
  btn.textContent = 'Starting\u2026';

  const progressWrap = document.getElementById(`progress-${itemId}`);
  progressWrap.classList.add('active');

  try {
    const ext = extFromUrl(video.url) || extFromMime(video.mime) || 'mp4';
    const filename = filenameFromUrl(video.url, ext);

    const result = await chrome.runtime.sendMessage({
      action: 'download',
      url: video.url,
      filename,
      mime: video.mime,
      tabId,
    });

    if (result.error) throw new Error(result.error);

    btn.textContent = 'Downloading\u2026';
    progressElements.set(result.downloadId, {
      fill: document.getElementById(`fill-${itemId}`),
      text: document.getElementById(`ptext-${itemId}`),
      btn,
      wrap: progressWrap,
    });
  } catch (err) {
    btn.disabled = false;
    btn.textContent = 'Retry';
    showProgressError(itemId, err.message);
  }
}

// ── Stream download handler (HLS/DASH with segments) ────────────────

async function onStreamDownload(video, itemId, tabId, streamType) {
  const btn = document.querySelector(`[data-item-id="${itemId}"]`);
  if (!btn || btn.disabled) return;

  const select = document.getElementById(`quality-${itemId}`);
  let downloadUrl = video.url;
  let representationId = null;

  if (select?.value) {
    if (streamType === 'dash') {
      representationId = select.value;
    } else {
      downloadUrl = select.value;
    }
  }

  btn.disabled = true;
  btn.textContent = 'Assembling\u2026';

  const progressWrap = document.getElementById(`progress-${itemId}`);
  progressWrap.classList.add('active');

  const jobId = `stream_${Date.now()}_${itemId}`;
  const title = video.title || 'video';
  const safeTitle = title.replace(/[^a-zA-Z0-9_\-. ]/g, '_').substring(0, 60);
  const filename = `${safeTitle}_${Date.now()}.${streamType === 'dash' ? 'mp4' : 'ts'}`;

  // Register stream progress tracking
  streamProgressElements.set(jobId, {
    fill: document.getElementById(`fill-${itemId}`),
    text: document.getElementById(`ptext-${itemId}`),
    ctrl: document.getElementById(`pctrl-${itemId}`),
    btn,
    wrap: progressWrap,
    itemId,
    jobId,
  });

  // Add pause/cancel controls
  const ctrlEl = document.getElementById(`pctrl-${itemId}`);
  ctrlEl.innerHTML = `
    <button type="button" class="btn btn-sm btn-secondary btn-pause" data-job-id="${jobId}">Pause</button>
    <button type="button" class="btn btn-sm btn-secondary btn-cancel" data-job-id="${jobId}">Cancel</button>
  `;
  ctrlEl.querySelector('.btn-pause').addEventListener('click', () => onPauseStream(jobId));
  ctrlEl.querySelector('.btn-cancel').addEventListener('click', () => onCancelStream(jobId));

  try {
    const result = await chrome.runtime.sendMessage({
      action: 'downloadStream',
      url: streamType === 'dash' ? video.url : downloadUrl,
      streamType,
      representationId,
      authHeaders: video._authHeaders || {},
      filename,
      tabId,
      jobId,
    });

    if (result.error) {
      throw new Error(result.error);
    }
  } catch (err) {
    btn.disabled = false;
    btn.textContent = 'Retry';
    showProgressError(itemId, err.message);
  }
}

// ── Stream pause / resume / cancel ──────────────────────────────────

async function onPauseStream(jobId) {
  const els = streamProgressElements.get(jobId);
  if (!els) return;

  const pauseBtn = els.ctrl.querySelector('.btn-pause');

  if (pauseBtn.textContent === 'Pause') {
    await chrome.runtime.sendMessage({ action: 'pauseStream', jobId });
    pauseBtn.textContent = 'Resume';
    els.btn.textContent = 'Paused';
  } else {
    await chrome.runtime.sendMessage({ action: 'resumeStream', jobId });
    pauseBtn.textContent = 'Pause';
    els.btn.textContent = 'Assembling\u2026';
  }
}

async function onCancelStream(jobId) {
  await chrome.runtime.sendMessage({ action: 'cancelStream', jobId });
  const els = streamProgressElements.get(jobId);
  if (!els) return;
  els.fill.style.width = '0%';
  els.text.textContent = 'Cancelled';
  els.btn.disabled = false;
  els.btn.textContent = 'Retry';
  els.ctrl.innerHTML = '';
  streamProgressElements.delete(jobId);
}

// ── Progress updates (simple downloads) ─────────────────────────────

function updateProgress(msg) {
  const els = progressElements.get(msg.downloadId);
  if (!els) return;

  if (msg.bytesReceived != null && msg.totalBytes > 0) {
    const pct = Math.round((msg.bytesReceived / msg.totalBytes) * 100);
    els.fill.style.width = `${pct}%`;
    els.text.textContent = `${formatBytes(msg.bytesReceived)} / ${formatBytes(msg.totalBytes)} (${pct}%)`;
  } else if (msg.bytesReceived != null) {
    els.text.textContent = `${formatBytes(msg.bytesReceived)} downloaded`;
    els.fill.style.width = '50%';
  }

  if (msg.state === 'complete') {
    els.fill.style.width = '100%';
    els.fill.classList.add('complete');
    els.text.textContent = 'Download complete';
    els.btn.textContent = 'Done';
    els.btn.disabled = true;
    progressElements.delete(msg.downloadId);
  }

  if (msg.state === 'interrupted' || msg.error) {
    els.fill.classList.add('error');
    els.fill.style.width = '100%';
    els.text.textContent = `Failed: ${msg.error || 'interrupted'}`;
    els.btn.textContent = 'Retry';
    els.btn.disabled = false;
    progressElements.delete(msg.downloadId);
  }
}

// ── Progress updates (stream segment downloads) ─────────────────────

function updateStreamProgress(msg) {
  const els = streamProgressElements.get(msg.jobId);
  if (!els) return;

  const pct = msg.totalSegments > 0
    ? Math.round((msg.completedSegments / msg.totalSegments) * 100)
    : 0;

  els.fill.style.width = `${pct}%`;

  const speed = msg.speed > 0 ? formatBytes(msg.speed) + '/s' : '';
  const remaining = msg.speed > 0 && msg.totalSegments > msg.completedSegments
    ? estimateRemaining(msg)
    : '';

  els.text.textContent = `Segment ${msg.completedSegments}/${msg.totalSegments} (${pct}%)` +
    (speed ? ` \u2014 ${speed}` : '') +
    (remaining ? ` \u2014 ${remaining} left` : '');

  if (msg.state === 'complete') {
    els.fill.style.width = '100%';
    els.fill.classList.add('complete');
    els.text.textContent = `Complete \u2014 ${formatBytes(msg.totalBytes)}`;
    els.btn.textContent = 'Saving\u2026';
    els.ctrl.innerHTML = '';
    streamProgressElements.delete(msg.jobId);
  }

  if (msg.state === 'error') {
    els.fill.classList.add('error');
    els.fill.style.width = '100%';
    els.text.textContent = `Error: ${msg.error || 'unknown'}`;
    els.btn.textContent = 'Retry';
    els.btn.disabled = false;
    els.ctrl.innerHTML = '';
    streamProgressElements.delete(msg.jobId);
  }
}

function estimateRemaining(msg) {
  if (!msg.completedSegments || !msg.totalSegments) return '';
  const elapsed = (Date.now() - msg.startTime) / 1000;
  const perSeg = elapsed / msg.completedSegments;
  const remaining = perSeg * (msg.totalSegments - msg.completedSegments);
  if (remaining < 60) return `${Math.round(remaining)}s`;
  return `${Math.round(remaining / 60)}m`;
}

// ── Video ID / referrer helpers ─────────────────────────────────────

/**
 * Referrer to offer for yt-dlp. Prefers the embedding page URL reported by
 * the content script (full path, e.g. .../members_home/archives.php).
 * Browsers strip cross-origin Referer headers to the origin, so a network
 * header for the same origin carries strictly less information; only when
 * the network header is for a different origin is it authoritative.
 * Pure (no DOM/chrome) so it can be unit-tested outside the browser.
 */
function primaryReferrer(iframe) {
  const page = iframe?.videoIdReferrer || null;
  const network = iframe?.networkReferrer || null;
  if (page && network && page !== network) {
    try {
      if (new URL(page).origin !== new URL(network).origin) return network;
    } catch { /* fall through to page URL */ }
  }
  return page || network || 'unknown';
}

function buildPlatformUrl(iframe) {
  if (iframe?.videoIdPlatform?.includes('youtube')) {
    return `https://www.youtube.com/watch?v=${iframe.videoId}`;
  }
  if (iframe?.videoIdPlatform?.includes('vimeo')) {
    return `https://player.vimeo.com/video/${iframe.videoId}`;
  }
  return iframe?.url || '';
}

// ── Zoomrec video download event creation ───────────────────────────

const ZOOMREC_EVENT_TYPE_VIDEO_DOWNLOAD = 3;
const ZOOMREC_DOWNLOAD_DURATION_MIN = 120;

// Server DATETIME_FORMAT is "%d/%m/%Y %H:%M" in the event timezone; the
// picker and the event timezone are both the browser's local timezone.
function formatZoomrecDtstart(date) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}/${date.getFullYear()} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function localInputValue(date) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function buildVideoDownloadPayload(iframe, userKey, when, timezone) {
  return {
    type: ZOOMREC_EVENT_TYPE_VIDEO_DOWNLOAD,
    title: iframe.title || `${iframe.videoIdPlatform || 'Video'} ${iframe.videoId}`,
    dtstart: formatZoomrecDtstart(when),
    timezone,
    duration: ZOOMREC_DOWNLOAD_DURATION_MIN,
    id: String(iframe.videoId),
    url: buildPlatformUrl(iframe),
    user_key: userKey,
    // The server resolves download options and postprocessing from config/video_download.yaml.
    instruction: JSON.stringify({
      process: [{
        video_download: {
          platform: iframe.videoIdPlatform || '',
          'video-id': String(iframe.videoId),
          'embed-url': iframe.url || '',
          referrer: primaryReferrer(iframe),
          'page-url': iframe.videoIdReferrer || '',
        },
      }],
    }),
  };
}

async function createVideoDownloadEvent(iframe, li, btn) {
  try {
    const s = await loadZoomrecSettings();
    if (!s.serverUrl || !s.apiKey) {
      showFeedback(btn, 'Set Zoomrec server address and API key in Settings first.');
      return;
    }
    const input = li.querySelector('.schedule-input');
    const when = input?.value ? new Date(input.value) : new Date();
    if (Number.isNaN(when.getTime())) {
      showFeedback(btn, 'Invalid scheduled date/time.');
      return;
    }
    btn.disabled = true;
    btn.textContent = 'Creating\u2026';
    const baseUrl = s.serverUrl.replace(/\/+$/, '');
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
    // External API determines the owner from the API key (user_key is overridden server-side)
    const payload = buildVideoDownloadPayload(iframe, '', when, timezone);
    const resp = await fetch(`${baseUrl}/external/event`, {
      method: 'POST',
      headers: { 'X-API-Key': s.apiKey, 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      let detail = '';
      try { detail = (await resp.json())?.error || ''; } catch { /* ignore */ }
      throw new Error(`Server returned ${resp.status}${detail ? ': ' + detail : ''}`);
    }
    showFeedback(btn, `Video download event created for ${payload.dtstart}.`);
    btn.textContent = 'Event Created';
  } catch (err) {
    console.error('[VideoDownloader Popup] Create video download event failed:', err);
    showFeedback(btn, `Failed: ${err.message}`);
    btn.disabled = false;
    btn.textContent = 'Create Video Download Event';
  }
}

async function copyToClipboard(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    document.body.appendChild(textarea);
    textarea.select();
    document.execCommand('copy');
    document.body.removeChild(textarea);
  }
}

function showFeedback(btn, message) {
  const card = btn.closest('.video-item');
  const feedback = card?.querySelector('.copy-feedback');
  if (!feedback) return;
  feedback.textContent = message;
  btn.disabled = true;
  setTimeout(() => { feedback.textContent = ''; btn.disabled = false; }, 2000);
}

// ── Shared helpers ──────────────────────────────────────────────────

function showProgressError(itemId, message) {
  const text = document.getElementById(`ptext-${itemId}`);
  const fill = document.getElementById(`fill-${itemId}`);
  const progressWrap = document.getElementById(`progress-${itemId}`);
  if (text) text.textContent = `Error: ${message}`;
  if (fill) { fill.classList.add('error'); fill.style.width = '100%'; }
  if (progressWrap) progressWrap.classList.add('active');
}

function escapeHtml(str) {
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}

function escapeAttr(str) {
  return str.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function truncate(str, max) {
  return str.length > max ? str.slice(0, max - 1) + '\u2026' : str;
}
