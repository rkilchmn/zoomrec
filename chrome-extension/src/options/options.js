/**
 * Options page — load/save user preferences to chrome.storage.sync and
 * Zoomrec server settings to chrome.storage.local (never synced,
 * secrets encrypted at rest via utils/secure_store.js).
 */

import { loadZoomrecSettings, saveZoomrecSettings } from '../utils/secure_store.js';

const DEFAULTS = {
  defaultFormat: '',
  // showNotifications: true,  // commented out together with the checkbox in options.html
};

const ids = Object.keys(DEFAULTS);

function load() {
  chrome.storage.sync.get(DEFAULTS, (items) => {
    for (const key of ids) {
      const el = document.getElementById(key);
      if (!el) continue;
      if (el.type === 'checkbox') {
        el.checked = items[key];
      } else {
        el.value = items[key];
      }
    }
  });
}

function save() {
  const values = {};
  for (const key of ids) {
    const el = document.getElementById(key);
    if (!el) continue;
    values[key] = el.type === 'checkbox' ? el.checked : el.value.trim();
  }

  chrome.storage.sync.set(values, async () => {
    await saveZoomrec();
    const status = document.getElementById('save-status');
    status.textContent = 'Saved';
    setTimeout(() => { status.textContent = ''; }, 2000);
  });
}

// Zoomrec server settings (local storage only — contains a password)
const ZR_DEFAULTS = { serverUrl: '', apiKey: '' };
const ZR_IDS = { serverUrl: 'zrServerUrl', apiKey: 'zrApiKey' };

async function loadZoomrec() {
  const decrypted = await loadZoomrecSettings();
  const settings = { ...ZR_DEFAULTS, ...decrypted };
  for (const [key, elId] of Object.entries(ZR_IDS)) {
    const el = document.getElementById(elId);
    if (el) el.value = settings[key] || '';
  }
}

async function saveZoomrec() {
  const settings = {};
  for (const [key, elId] of Object.entries(ZR_IDS)) {
    const el = document.getElementById(elId);
    settings[key] = el ? ((key === 'password' || key === 'apiKey') ? el.value : el.value.trim()) : '';
  }
  await saveZoomrecSettings(settings);
}

document.addEventListener('DOMContentLoaded', () => {
  load();
  loadZoomrec();
});
document.getElementById('btn-save').addEventListener('click', save);
