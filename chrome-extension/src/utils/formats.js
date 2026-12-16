/**
 * Video format utilities — MIME type mapping, quality labels, and size estimation.
 */

export const MIME_TO_EXT = {
  'video/mp4': 'mp4',
  'video/webm': 'webm',
  'video/ogg': 'ogv',
  'video/x-matroska': 'mkv',
  'video/quicktime': 'mov',
  'video/x-msvideo': 'avi',
  'video/x-flv': 'flv',
  'application/vnd.apple.mpegurl': 'm3u8',
  'application/x-mpegURL': 'm3u8',
  'application/dash+xml': 'mpd',
};

export const VIDEO_EXTENSIONS = new Set([
  'mp4', 'webm', 'ogv', 'mkv', 'mov', 'avi', 'flv', 'm3u8', 'mpd', 'ts',
]);

/** Guess extension from a URL path. */
export function extFromUrl(url) {
  try {
    const pathname = new URL(url).pathname;
    const ext = pathname.split('.').pop()?.toLowerCase();
    if (ext && VIDEO_EXTENSIONS.has(ext)) return ext;
  } catch { /* ignore */ }
  return null;
}

/** Guess extension from a MIME type. */
export function extFromMime(mime) {
  if (!mime) return null;
  const base = mime.split(';')[0].trim().toLowerCase();
  return MIME_TO_EXT[base] ?? null;
}

/** Human-readable file size. */
export function formatBytes(bytes) {
  if (bytes == null || bytes <= 0) return 'Unknown size';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  let size = bytes;
  while (size >= 1024 && i < units.length - 1) { size /= 1024; i++; }
  return `${size.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

/** Build a quality label from width/height. */
export function qualityLabel(width, height) {
  if (!height) return '';
  if (height >= 2160) return '4K';
  if (height >= 1440) return '1440p';
  if (height >= 1080) return '1080p';
  if (height >= 720) return '720p';
  if (height >= 480) return '480p';
  if (height >= 360) return '360p';
  if (height >= 240) return '240p';
  return `${height}p`;
}

/** Format a duration in seconds as h:mm:ss / m:ss; null if unknown/live. */
export function formatDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

/** Format a bitrate in bits/sec as e.g. "4.5 Mbps" / "850 kbps". */
export function formatBitrate(bps) {
  if (!Number.isFinite(bps) || bps <= 0) return null;
  if (bps >= 1_000_000) return `${(bps / 1_000_000).toFixed(1)} Mbps`;
  return `${Math.round(bps / 1000)} kbps`;
}

/** Derive average bitrate (bits/sec) from a known size + duration. */
export function estimateBitrate(sizeBytes, durationSec) {
  if (!sizeBytes || !Number.isFinite(durationSec) || durationSec <= 0) return null;
  return Math.round((sizeBytes * 8) / durationSec);
}

/** Estimated download size (bytes) from bitrate × duration. */
export function estimateSize(bitrateBps, durationSec) {
  if (!bitrateBps || !Number.isFinite(durationSec) || durationSec <= 0) return null;
  return Math.round((bitrateBps * durationSec) / 8);
}

/** "1920×1080" when both dimensions are known, else null. */
export function formatResolution(width, height) {
  if (!width || !height) return null;
  return `${width}×${height}`;
}

const CODEC_LABELS = [
  [/^avc/i, 'H.264'], [/^hev1|^hvc1/i, 'HEVC'], [/^vp09|^vp9/i, 'VP9'],
  [/^av01/i, 'AV1'], [/^mp4a/i, 'AAC'], [/^opus/i, 'Opus'], [/^ac-3|ec-3/i, 'AC-3'],
  [/^mp3/i, 'MP3'],
];

/** Human label for the first codec in a HLS/DASH codec string, if recognizable. */
export function shortCodec(codecs) {
  if (!codecs) return null;
  const first = String(codecs).split(',')[0].trim();
  if (!first) return null;
  for (const [re, label] of CODEC_LABELS) {
    if (re.test(first)) return label;
  }
  return first;
}

/** Derive a filename from a URL, with fallback. */
export function filenameFromUrl(url, fallbackExt = 'mp4') {
  try {
    const pathname = new URL(url).pathname;
    const segments = pathname.split('/').filter(Boolean);
    const last = segments.pop() || '';
    if (last && /\.\w{2,5}$/.test(last)) return decodeURIComponent(last);
  } catch { /* ignore */ }
  return `video_${Date.now()}.${fallbackExt}`;
}
