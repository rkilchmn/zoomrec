/**
 * Protected storage for Zoomrec settings (API key).
 *
 * Secrets are stored in chrome.storage.local encrypted with AES-GCM.
 * The non-extractable encryption key lives in IndexedDB (same extension
 * origin), so the stored values in the profile are ciphertext. This
 * protects against casual inspection of the profile files; it cannot
 * protect against an attacker who already controls the unlocked browser
 * profile — the server-side protections (hashed keys, scopes, expiry,
 * revocation) remain the authoritative boundary.
 *
 * Legacy plaintext values (without the enc:v1: prefix) are read as-is
 * and migrated to encrypted form on the next save. Encryption failures
 * fall back to plaintext so settings keep working.
 */

const DB_NAME = 'zoomrec-secure-store';
const STORE_NAME = 'keys';
const KEY_ID = 'settings-aes-key';
const ENC_PREFIX = 'enc:v1:';

function openDb() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => {
      request.result.createObjectStore(STORE_NAME);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function idbGet(store, key) {
  return new Promise((resolve, reject) => {
    const request = store.get(key);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function idbPut(store, key, value) {
  return new Promise((resolve, reject) => {
    const request = store.put(value, key);
    request.onsuccess = () => resolve();
    request.onerror = () => reject(request.error);
  });
}

async function getOrCreateKey() {
  const db = await openDb();
  try {
    const tx = db.transaction(STORE_NAME, 'readonly');
    const existing = await idbGet(tx.objectStore(STORE_NAME), KEY_ID);
    if (existing) return existing;

    const key = await crypto.subtle.generateKey(
      { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
    const writeTx = db.transaction(STORE_NAME, 'readwrite');
    await idbPut(writeTx.objectStore(STORE_NAME), KEY_ID, key);
    return key;
  } finally {
    db.close();
  }
}

function bytesToBase64(bytes) {
  let binary = '';
  const CHUNK = 0x8000;
  for (let i = 0; i < bytes.length; i += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(i, i + CHUNK));
  }
  return btoa(binary);
}

function base64ToBytes(base64) {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

export async function encryptSecret(plain) {
  if (!plain) return plain || '';
  if (plain.startsWith(ENC_PREFIX)) return plain;
  try {
    const key = await getOrCreateKey();
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const cipher = await crypto.subtle.encrypt(
      { name: 'AES-GCM', iv }, key, new TextEncoder().encode(plain));
    const combined = new Uint8Array(iv.length + cipher.byteLength);
    combined.set(iv, 0);
    combined.set(new Uint8Array(cipher), iv.length);
    return ENC_PREFIX + bytesToBase64(combined);
  } catch (err) {
    console.warn('[VideoDownloader] Secret encryption failed, storing as-is:', err);
    return plain;
  }
}

export async function decryptSecret(stored) {
  if (!stored || !stored.startsWith(ENC_PREFIX)) return stored || '';
  try {
    const key = await getOrCreateKey();
    const combined = base64ToBytes(stored.slice(ENC_PREFIX.length));
    const iv = combined.subarray(0, 12);
    const cipher = combined.subarray(12);
    const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv }, key, cipher);
    return new TextDecoder().decode(plain);
  } catch (err) {
    console.warn('[VideoDownloader] Secret decryption failed:', err);
    return '';
  }
}

const SECRET_FIELDS = ['password', 'apiKey'];

export async function loadZoomrecSettings() {
  const { zoomrecSettings } = await chrome.storage.local.get('zoomrecSettings');
  const settings = zoomrecSettings || {};
  for (const field of SECRET_FIELDS) {
    settings[field] = await decryptSecret(settings[field]);
  }
  return settings;
}

export async function saveZoomrecSettings(settings) {
  const stored = { ...settings };
  for (const field of SECRET_FIELDS) {
    stored[field] = await encryptSecret(stored[field]);
  }
  await chrome.storage.local.set({ zoomrecSettings: stored });
}
