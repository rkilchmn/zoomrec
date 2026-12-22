/**
 * Background service worker — coordinates content scripts, popup, and
 * downloads. Handles network interception, iframe stream resolution,
 * AES-encrypted segment assembly, and auth forwarding.
 */

import { extFromUrl, extFromMime, filenameFromUrl, formatBytes } from '../utils/formats.js';
import {
  parseMasterPlaylist, parseMediaPlaylistDetailed,
  isMasterPlaylist, isHlsPlaylist,
} from '../utils/hls-parser.js';
import { parseMpd, isDashManifest } from '../utils/dash-parser.js';
import {
  classifyIframe, extractAuthTokens, buildAuthHeaders,
  resolveManifestsFromEmbed,
} from '../utils/iframe-resolver.js';
import {
  startSegmentDownload, pauseDownload, resumeDownload,
  cancelDownload, getJobState, listJobs,
} from '../utils/segment-downloader.js';
import {
  createFetcherSet, fetchWithStrategy, fetchTextWithStrategy,
  getCookiesForUrl,
} from '../utils/fetch-strategy.js';

// ── Network-level video detection ───────────────────────────────────

/**
 * Per-tab map of video URLs discovered via network interception.
 * @type {Map<number, Map<string, NetworkVideo>>}
 */
const networkVideos = new Map();

/**
 * Per-tab map of manifest URLs discovered via network interception.
 * These are .m3u8 / .mpd URLs from iframe origins.
 * @type {Map<number, Map<string, string>>}
 */
const networkManifests = new Map();

/**
 * `${tabId}:${videoId}` -> Referer captured from network requests.
 * Persisted to chrome.storage.session: an MV3 service worker is killed
 * after ~30s idle, so an in-memory-only map loses every referrer before
 * the popup is opened.
 * @type {Map<string, string>}
 */
const videoReferrers = new Map();

const REFERRERS_STORAGE_KEY = 'videoReferrersByTab';
let restoreReferrersPromise = null;

function restoreReferrers() {
  if (!restoreReferrersPromise) {
    restoreReferrersPromise = (async () => {
      try {
        const data = await chrome.storage.session.get(REFERRERS_STORAGE_KEY);
        const byTab = data?.[REFERRERS_STORAGE_KEY] || {};
        for (const [tabId, refs] of Object.entries(byTab)) {
          for (const [videoId, referrer] of Object.entries(refs || {})) {
            const key = `${tabId}:${videoId}`;
            if (!videoReferrers.has(key)) videoReferrers.set(key, referrer);
          }
        }
      } catch { /* session storage unavailable */ }
    })();
  }
  return restoreReferrersPromise;
}

function persistReferrers() {
  const byTab = {};
  for (const [key, referrer] of videoReferrers) {
    const sep = key.indexOf(':');
    const tabId = key.slice(0, sep);
    const videoId = key.slice(sep + 1);
    (byTab[tabId] ||= {})[videoId] = referrer;
  }
  return chrome.storage.session.set({ [REFERRERS_STORAGE_KEY]: byTab }).catch(() => {});
}

function clearReferrersForTab(tabId) {
  const prefix = `${tabId}:`;
  let changed = false;
  for (const key of [...videoReferrers.keys()]) {
    if (key.startsWith(prefix)) { videoReferrers.delete(key); changed = true; }
  }
  if (changed) persistReferrers();
}

restoreReferrers();

const VIDEO_CONTENT_TYPES = [
  'video/', 'application/vnd.apple.mpegurl', 'application/x-mpegurl',
  'application/dash+xml',
];

const VIDEO_URL_RE = /\.(mp4|webm|ogv|mkv|m3u8|mpd)(\?|#|$)/i;
const MANIFEST_URL_RE = /\.(m3u8|mpd)(\?|#|$)/i;
const SEGMENT_URL_RE = /\.(ts|m4s|m4v|m4a|m4i)(\?|#|$)/i;
const KEY_URL_RE = /\.(key|bin)(\?|#|$)/i;
const INIT_SEGMENT_RE = /\.(m4i|m4s|m4v|m4a)(\?|#|$)/i;

/**
 * Filenames that indicate a sub-resource of a master manifest, not a
 * standalone downloadable. These clutter the UI.
 */
const SUB_RESOURCE_NAMES = /\/(index|chunklist|media|segment|init|initSection)\d*\.m3u8(\?|#|$)/i;

// Video ID extraction patterns for network requests. Keys are registrable
// domains (suffix match); tested against pathname + search. Keep in sync
// with VIDEO_ID_PATTERNS in src/content/detector.js.
const NETWORK_VIDEO_ID_PATTERNS = {
  'vimeo.com': [/\/video\/(\d+)/],
  'youtube.com': [/\/embed\/([a-zA-Z0-9_-]{11})/, /[?&]v=([a-zA-Z0-9_-]{11})/],
  'youtube-nocookie.com': [/\/embed\/([a-zA-Z0-9_-]{11})/],
  'youtu.be': [/^\/([a-zA-Z0-9_-]{11})/],
  'mux.com': [/^\/([a-zA-Z0-9_-]+)/],
  'wistia.com': [/\/embed\/iframe\/([a-zA-Z0-9_-]+)/],
  'wistia.net': [/\/embed\/iframe\/([a-zA-Z0-9_-]+)/],
  'mediadelivery.net': [/\/embed\/([a-zA-Z0-9_-]+)/],
  'cloudinary.com': [/\/embed\/([a-zA-Z0-9_-]+)/],
  'brightcove.net': [/[?&]videoId=([a-zA-Z0-9_-]+)/],
  'brightcove.com': [/[?&]videoId=([a-zA-Z0-9_-]+)/],
};

function extractVideoIdFromNetworkUrl(url) {
  try {
    const u = new URL(url);
    const haystack = u.pathname + u.search;
    for (const domain of Object.keys(NETWORK_VIDEO_ID_PATTERNS)) {
      if (u.hostname !== domain && !u.hostname.endsWith('.' + domain)) continue;
      for (const pattern of NETWORK_VIDEO_ID_PATTERNS[domain]) {
        const match = haystack.match(pattern);
        if (match) return match[1];
      }
      return null;
    }
  } catch { }
  return null;
}

/**
 * Best-effort human-readable title from a URL: the last path segment
 * (URL-decoded). Used for manifest (m3u8/mpd) entries, which carry no
 * video-element title.
 */
function extractTitleFromUrl(url) {
  try {
    const u = new URL(url);
    const last = u.pathname.split('/').filter(Boolean).pop() || '';
    return decodeURIComponent(last);
  } catch { }
  return '';
}

/**
 * Decide whether a webRequest event carries the embedding page's Referer
 * for a known video platform. Only document loads (main/sub frame) count:
 * XHRs made by the player page itself carry the player as Referer.
 * Pure (no chrome APIs) so it can be unit-tested outside the browser.
 */
function referrerCaptureFromRequest(details) {
  if (!details || details.tabId < 0) return null;
  if (details.type !== 'main_frame' && details.type !== 'sub_frame') return null;
  const videoId = extractVideoIdFromNetworkUrl(details.url);
  if (!videoId) return null;
  const refHeader = (details.requestHeaders || [])
    .find(h => h.name.toLowerCase() === 'referer');
  const referrer = refHeader?.value;
  if (!referrer || !/^https?:\/\//i.test(referrer)) return null;
  try {
    if (new URL(referrer).origin === new URL(details.url).origin) return null; // self-referrer
  } catch { return null; }
  return { videoId, referrer, tabId: details.tabId };
}

chrome.webRequest.onHeadersReceived.addListener(
  (details) => {
    if (details.tabId < 0) return;

    const contentType = details.responseHeaders
      ?.find(h => h.name.toLowerCase() === 'content-type')?.value || '';

    const isVideoMime = VIDEO_CONTENT_TYPES.some(t =>
      contentType.toLowerCase().includes(t));
    const isVideoExt = VIDEO_URL_RE.test(details.url);
    const isManifest = MANIFEST_URL_RE.test(details.url);

    if (!isVideoMime && !isVideoExt) return;

    const contentLength = details.responseHeaders
      ?.find(h => h.name.toLowerCase() === 'content-length')?.value;
    // e.g. video/mp4; codecs="avc1.640028, mp4a.40.2"
    const contentCodecs = contentType.match(/codecs=["']?([^"';]+)/i)?.[1]?.trim() || null;

    // Track manifests separately for iframe resolution
    if (isManifest) {
      if (!networkManifests.has(details.tabId)) {
        networkManifests.set(details.tabId, new Map());
      }
      networkManifests.get(details.tabId).set(details.url, contentType);
    }

    // Track videos
    if (!networkVideos.has(details.tabId)) {
      networkVideos.set(details.tabId, new Map());
    }
    const tabMap = networkVideos.get(details.tabId);

    // Skip individual segments, init segments, keys, and sub-resource playlists
    if (SEGMENT_URL_RE.test(details.url) || KEY_URL_RE.test(details.url)) return;
    if (INIT_SEGMENT_RE.test(details.url)) return;
    if (SUB_RESOURCE_NAMES.test(details.url)) return;

    if (!tabMap.has(details.url)) {
      tabMap.set(details.url, {
        url: details.url,
        type: isManifest ? 'stream' : 'direct',
        mime: contentType.split(';')[0].trim() || null,
        codecs: contentCodecs,
        size: contentLength ? parseInt(contentLength, 10) : null,
        width: null,
        height: null,
        duration: null,
        poster: null,
        title: extractTitleFromUrl(details.url),
      });
    }

    updateBadge(details.tabId);
  },
  { urls: ['<all_urls>'] },
  ['responseHeaders'],
);

// Capture the embedding page's Referer for known video platforms.
// requestHeaders is only delivered to onBeforeSendHeaders (never to
// onHeadersReceived / onBeforeRequest), so this must be a separate listener.
chrome.webRequest.onBeforeSendHeaders.addListener(
  async (details) => {
    const capture = referrerCaptureFromRequest(details);
    if (!capture) return;
    await restoreReferrers();
    const key = `${capture.tabId}:${capture.videoId}`;
    if (videoReferrers.get(key) === capture.referrer) return;
    videoReferrers.set(key, capture.referrer);
    console.log(`[VideoDownloader] Captured referrer for ${capture.videoId}: ${capture.referrer}`);
    await persistReferrers();
  },
  { urls: ['<all_urls>'] },
  ['requestHeaders'],
);

// Clean up when a tab closes.
chrome.tabs.onRemoved.addListener((tabId) => {
  networkVideos.delete(tabId);
  networkManifests.delete(tabId);
  clearReferrersForTab(tabId);
});

// Reset on navigation. Clearing at main-frame commit is safe: iframe
// referrers for the new page are captured after this point.
chrome.webNavigation?.onCommitted?.addListener((details) => {
  if (details.frameId === 0) {
    networkVideos.delete(details.tabId);
    networkManifests.delete(details.tabId);
    clearReferrersForTab(details.tabId);
    updateBadge(details.tabId);
  }
});

// ── Badge ───────────────────────────────────────────────────────────

function updateBadge(tabId) {
  const count = networkVideos.get(tabId)?.size || 0;
  chrome.action.setBadgeText({
    text: count > 0 ? String(count) : '',
    tabId,
  });
  chrome.action.setBadgeBackgroundColor({ color: '#6C5CE7', tabId });
}

// ── Simple (non-stream) download management ─────────────────────────

/** @type {Map<number, { downloadId: number, url: string, tabId: number }>} */
const activeDownloads = new Map();

async function startSimpleDownload(url, filename, tabId) {
  const settings = await chrome.storage.sync.get({
    defaultFormat: '',
  });

  const opts = { url };

  if (filename) {
    opts.filename = filename;
  }

  if (settings.defaultFormat && filename) {
    const ext = settings.defaultFormat;
    opts.filename = opts.filename.replace(/\.\w+$/, `.${ext}`);
  }

  return new Promise((resolve, reject) => {
    chrome.downloads.download(opts, (downloadId) => {
      if (chrome.runtime.lastError) {
        reject(new Error(chrome.runtime.lastError.message));
        return;
      }
      activeDownloads.set(downloadId, { downloadId, url, tabId });
      resolve(downloadId);
    });
  });
}

// Relay download progress to the popup.
chrome.downloads.onChanged.addListener((delta) => {
  const info = activeDownloads.get(delta.id);
  if (!info) return;

  const update = { downloadId: delta.id };

  if (delta.state) {
    update.state = delta.state.current;
    if (delta.state.current === 'complete' || delta.state.current === 'interrupted') {
      activeDownloads.delete(delta.id);
    }
  }

  if (delta.error) {
    update.error = delta.error.current;
  }

  chrome.runtime.sendMessage({ action: 'downloadProgress', ...update }).catch(() => {});
});

// Periodic progress polling.
setInterval(async () => {
  for (const [downloadId] of activeDownloads) {
    try {
      const [item] = await chrome.downloads.search({ id: downloadId });
      if (item) {
        chrome.runtime.sendMessage({
          action: 'downloadProgress',
          downloadId,
          bytesReceived: item.bytesReceived,
          totalBytes: item.totalBytes,
          state: item.state,
        }).catch(() => {});
      }
    } catch { /* popup may be closed */ }
  }
}, 500);

// ── Auth forwarding ─────────────────────────────────────────────────
// getCookiesForUrl is now imported from fetch-strategy.js

/**
 * Build full auth context for a video platform URL (iframe resolution).
 */
async function buildFullAuthHeaders(platformUrl) {
  const tokens = extractAuthTokens(platformUrl);
  const cookies = await getCookiesForUrl(platformUrl);
  return buildAuthHeaders(tokens, cookies);
}

// ── HLS quality expansion (enhanced) ────────────────────────────────

async function expandHls(masterUrl, authHeaders = {}, tabId = null) {
  try {
    const ctx = { tabId, authHeaders };
    const body = await fetchTextWithStrategy(masterUrl, 'manifest', ctx);

    if (!isHlsPlaylist(body)) return { variants: [], encrypted: false, totalDuration: 0, segmentCount: 0 };

    if (!isMasterPlaylist(body)) {
      const detail = parseMediaPlaylistDetailed(body, masterUrl);
      return {
        variants: [{ url: masterUrl, label: 'Default', bandwidth: 0, averageBandwidth: 0, frameRate: null, width: null, height: null, codecs: '' }],
        encrypted: detail.encrypted,
        totalDuration: detail.totalDuration,
        segmentCount: detail.segments.length,
      };
    }

    const variants = parseMasterPlaylist(body, masterUrl);
    let encrypted = false;
    let totalDuration = 0;
    let segmentCount = 0;
    if (variants.length > 0) {
      try {
        const vBody = await fetchTextWithStrategy(variants[0].url, 'manifest', ctx);
        const detail = parseMediaPlaylistDetailed(vBody, variants[0].url);
        encrypted = detail.encrypted;
        totalDuration = detail.totalDuration;
        segmentCount = detail.segments.length;
      } catch { /* best effort */ }
    }

    return { variants, encrypted, totalDuration, segmentCount };
  } catch {
    return { variants: [], encrypted: false };
  }
}

// ── DASH quality expansion ──────────────────────────────────────────

async function expandDash(mpdUrl, authHeaders = {}, tabId = null) {
  try {
    const ctx = { tabId, authHeaders };
    const body = await fetchTextWithStrategy(mpdUrl, 'manifest', ctx);

    if (!isDashManifest(body)) return { video: [], audio: [] };

    return parseMpd(body, mpdUrl);
  } catch {
    return { video: [], audio: [] };
  }
}

// ── Iframe stream resolution ────────────────────────────────────────

async function resolveIframe(iframeUrl, tabId) {
  const authHeaders = await buildFullAuthHeaders(iframeUrl);

  // Strategy 1: Check if we already intercepted manifests from this origin
  const tabManifests = networkManifests.get(tabId);
  if (tabManifests) {
    const iframeOrigin = new URL(iframeUrl).origin;
    const matchingManifests = [];
    for (const [url] of tabManifests) {
      if (url.startsWith(iframeOrigin) || MANIFEST_URL_RE.test(url)) {
        matchingManifests.push(url);
      }
    }
    if (matchingManifests.length > 0) {
      return { manifests: matchingManifests, authHeaders };
    }
  }

  // Strategy 2: Fetch embed page and parse for manifest URLs
  try {
    const result = await resolveManifestsFromEmbed(iframeUrl, authHeaders);
    return { ...result, authHeaders };
  } catch (err) {
    return { manifests: [], authHeaders, error: err.message };
  }
}

// ── Stream download orchestration ───────────────────────────────────

/**
 * Download an HLS stream: resolve manifest → fetch segments → decrypt → assemble.
 */
async function downloadHlsStream(opts) {
  const { variantUrl, authHeaders = {}, filename, tabId, jobId } = opts;

  const fetchers = createFetcherSet(tabId, authHeaders);

  const body = await fetchTextWithStrategy(variantUrl, 'manifest', { tabId, authHeaders });
  const playlist = parseMediaPlaylistDetailed(body, variantUrl);

  const ext = 'ts';
  const finalFilename = filename || `video_${Date.now()}.${ext}`;

  return new Promise((resolve, reject) => {
    startSegmentDownload({
      jobId,
      segments: playlist.segments.map(seg => ({
        url: seg.url,
        sequence: seg.sequence,
        key: seg.key,
      })),
      initSegment: null,
      outputExt: ext,
      keyFetcher: fetchers.keyFetcher,
      segmentFetcher: fetchers.segmentFetcher,
      onProgress: (job) => {
        chrome.runtime.sendMessage({
          action: 'streamProgress',
          jobId,
          ...job,
          speed: job.totalBytes / ((Date.now() - job.startTime) / 1000),
        }).catch(() => {});
      },
      onComplete: async (blob) => {
        const url = URL.createObjectURL(blob);
        try {
          const downloadId = await startSimpleDownload(url, finalFilename, tabId);
          resolve({ downloadId, jobId });
        } catch (err) {
          reject(err);
        } finally {
          setTimeout(() => URL.revokeObjectURL(url), 60000);
        }
      },
      onError: reject,
    });
  });
}

/**
 * Download a DASH stream: resolve MPD → fetch segments → assemble.
 */
async function downloadDashStream(opts) {
  const { representationId, mpdUrl, authHeaders = {}, filename, tabId, jobId } = opts;

  const fetchers = createFetcherSet(tabId, authHeaders);

  const body = await fetchTextWithStrategy(mpdUrl, 'manifest', { tabId, authHeaders });
  const mpd = parseMpd(body, mpdUrl);

  const allReps = [...mpd.video, ...mpd.audio];
  const rep = allReps.find(r => r.id === representationId) || mpd.video[0];
  if (!rep) throw new Error('No representation found');

  let initSegment = null;
  if (rep.initUrl) {
    initSegment = await fetchWithStrategy(rep.initUrl, 'segment', { tabId, authHeaders });
  }

  const ext = 'mp4';
  const finalFilename = filename || `video_${Date.now()}.${ext}`;

  return new Promise((resolve, reject) => {
    startSegmentDownload({
      jobId,
      segments: rep.segmentUrls.map((url, i) => ({
        url,
        sequence: i,
        key: null,
      })),
      initSegment,
      outputExt: ext,
      keyFetcher: fetchers.keyFetcher,
      segmentFetcher: fetchers.segmentFetcher,
      onProgress: (job) => {
        chrome.runtime.sendMessage({
          action: 'streamProgress',
          jobId,
          ...job,
          speed: job.totalBytes / ((Date.now() - job.startTime) / 1000),
        }).catch(() => {});
      },
      onComplete: async (blob) => {
        const url = URL.createObjectURL(blob);
        try {
          const downloadId = await startSimpleDownload(url, finalFilename, tabId);
          resolve({ downloadId, jobId });
        } catch (err) {
          reject(err);
        } finally {
          setTimeout(() => URL.revokeObjectURL(url), 60000);
        }
      },
      onError: reject,
    });
  });
}

// ── Message handler ─────────────────────────────────────────────────

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  handleMessage(msg, sender).then(sendResponse).catch((err) => {
    sendResponse({ error: err.message });
  });
  return true; // async
});

async function handleMessage(msg, _sender) {
  switch (msg.action) {
    // ── Existing actions ──

    case 'getNetworkVideos': {
      const tabId = msg.tabId;
      const map = networkVideos.get(tabId);
      return { videos: map ? Array.from(map.values()) : [] };
    }

    case 'download': {
      const ext = extFromUrl(msg.url) || extFromMime(msg.mime) || 'mp4';
      const filename = msg.filename || filenameFromUrl(msg.url, ext);
      const downloadId = await startSimpleDownload(msg.url, filename, msg.tabId);
      return { downloadId };
    }

    case 'expandHls': {
      const authHeaders = msg.authHeaders || {};
      const result = await expandHls(msg.url, authHeaders, msg.tabId || null);
      return result;
    }

    case 'getDownloadState': {
      const states = {};
      for (const [id] of activeDownloads) {
        try {
          const [item] = await chrome.downloads.search({ id });
          if (item) states[id] = item;
        } catch { /* ignore */ }
      }
      return { states };
    }

    // ── New iframe/stream actions ──

    case 'resolveIframe': {
      return await resolveIframe(msg.url, msg.tabId);
    }

    case 'expandDash': {
      const authHeaders = msg.authHeaders || {};
      const result = await expandDash(msg.url, authHeaders, msg.tabId || null);
      return result;
    }

    case 'downloadStream': {
      const jobId = msg.jobId || `stream_${Date.now()}`;
      const authHeaders = msg.authHeaders || {};

      if (msg.streamType === 'dash') {
        return await downloadDashStream({
          representationId: msg.representationId,
          mpdUrl: msg.url,
          authHeaders,
          filename: msg.filename,
          tabId: msg.tabId,
          jobId,
        });
      } else {
        // Default to HLS
        return await downloadHlsStream({
          variantUrl: msg.url,
          authHeaders,
          filename: msg.filename,
          tabId: msg.tabId,
          jobId,
        });
      }
    }

    case 'pauseStream': {
      pauseDownload(msg.jobId);
      return { ok: true };
    }

    case 'resumeStream': {
      resumeDownload(msg.jobId);
      return { ok: true };
    }

    case 'cancelStream': {
      cancelDownload(msg.jobId);
      return { ok: true };
    }

    case 'getStreamJobs': {
      return { jobs: listJobs() };
    }

    case 'getStreamJobState': {
      return { job: getJobState(msg.jobId) };
    }

    case 'getAuthHeaders': {
      const headers = await buildFullAuthHeaders(msg.url);
      return { headers };
    }

    case 'getVideoReferrers': {
      await restoreReferrers();
      const referrers = {};
      const prefix = msg.tabId != null ? `${msg.tabId}:` : null;
      for (const [key, referrer] of videoReferrers) {
        if (prefix) {
          if (key.startsWith(prefix)) referrers[key.slice(prefix.length)] = referrer;
        } else {
          referrers[key.slice(key.indexOf(':') + 1)] = referrer;
        }
      }
      return { referrers };
    }

    default:
      return { error: 'Unknown action' };
  }
}
