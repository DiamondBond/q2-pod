import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import test from 'node:test';
import { matchLanguage } from './language.mjs';

const html = readFileSync('index.html', 'utf8');
const choices = [...html.matchAll(/<option value="([^"]+)"/g)].map((m) => m[1]);
const keys = new Set([...html.matchAll(/data-t="(\w+)"/g)].map((m) => m[1]));
for (const key of ['home', 'playing', 'synced', 'albums', 'quick', 'advanced']) keys.add(key);

test('the picker and translation files agree', () => {
  assert.equal(choices[0], 'en');
  assert.deepEqual(choices.slice(1).map((lang) => `${lang}.json`).sort(), readdirSync('lang').sort());
  for (const lang of choices) assert.equal(matchLanguage([lang], choices), lang);
});

test('regional preferences, scripts and fallbacks', () => {
  for (const [want, ...tags] of [
    ['ja', 'ja-JP', 'en'], ['en', 'en-GB', 'ja'], ['de', 'xx', 'de-AT'],
    ['pt-PT', 'pt'], ['pt-BR', 'pt_BR'], ['nb', 'no-NO'], ['ca-valencia', 'ca-ES-valencia'],
    ['zh-HK', 'zh-TW'], ['zh-HK', 'zh-Hant-CN'], ['zh-CN', 'zh-Hans-HK'], ['zh-CN', 'zh'],
    [undefined, 'xx', '../ja'],
  ]) assert.equal(matchLanguage(tags, choices), want);
});

// The number of links, code samples and other inline elements kept from index.html.
const slots = {
  featureTitle: 1, coverText: 1, eqText: 3, lyricsText: 1, libraryText: 1, streamingText: 1, podcastsText: 1, storeText: 1,
  boot: 1, rockboxText: 1, step1: 1, step3: 1, step4: 1, wifi: 1, backup: 1, stock: 2,
  recover: 2, setup: 3, review: 1, summary: 1, compare: 2, scope: 1, license: 1,
};
for (const lang of choices.slice(1)) test(lang, () => {
  const words = JSON.parse(readFileSync(`lang/${lang}.json`, 'utf8'));
  assert.deepEqual(new Set(Object.keys(words)), keys);
  for (const [key, text] of Object.entries(words)) {
    assert.ok(text.trim(), key);
    const found = [];
    const plain = text.replace(/\{(\d+)(?::[^{}]+)?\}/g, (_, n) => { found.push(Number(n)); return ''; });
    assert.doesNotMatch(plain, /[{}]/, key);
    assert.deepEqual(found.sort(), Array.from({ length: slots[key] || 0 }, (_, i) => i + 1), key);
  }
});
