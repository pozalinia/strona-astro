#!/usr/bin/env node
/**
 * Kontrola integralności strony i konfiguracji CMS:
 *   1. Poprawność YAML w public/admin/config.yml (w tym relacji kolekcji).
 *   2. Integralność odwołań (autorzy, tagi, wpisy, kafelki, kolejność czytania).
 *   3. Higiena mediów i WCAG (alt na nowych grafikach, brak wygasających linków FB).
 *   4. Kontrola wszystkich wewnętrznych linków i obrazków w dist/ (jeśli zbudowane).
 */
import fs from 'node:fs';
import path from 'node:path';
import yaml from 'js-yaml';

const ROOT = process.cwd();
const errors = [];
const warnings = [];

const err = (msg) => errors.push(msg);
const warn = (msg) => warnings.push(msg);

function listStems(dir, ext) {
  if (!fs.existsSync(dir)) return new Set();
  return new Set(
    fs.readdirSync(dir)
      .filter((f) => f.endsWith(ext))
      .map((f) => f.slice(0, -ext.length)),
  );
}

function readFrontmatter(filePath) {
  const raw = fs.readFileSync(filePath, 'utf8').replace(/\r\n/g, '\n');
  const m = raw.match(/^---\n([\s\S]*?)\n---/);
  if (!m) {
    err(`${path.relative(ROOT, filePath)}: brak poprawnego frontmattera YAML`);
    return null;
  }
  try {
    return yaml.load(m[1]) || {};
  } catch (e) {
    err(`${path.relative(ROOT, filePath)}: błąd YAML – ${e.message}`);
    return null;
  }
}

// 1. Walidacja public/admin/config.yml
const cmsConfigPath = path.join(ROOT, 'public/admin/config.yml');
try {
  const cms = yaml.load(fs.readFileSync(cmsConfigPath, 'utf8'));
  const names = new Set((cms.collections || []).filter((c) => c.name).map((c) => c.name));
  for (const col of cms.collections || []) {
    if (col.divider) continue;
    if (col.folder && !fs.existsSync(path.join(ROOT, col.folder))) {
      err(`config.yml: kolekcja „${col.name}” wskazuje nieistniejący katalog ${col.folder}`);
    }
    const checkFields = (fields = []) => {
      for (const f of fields) {
        if (f.widget === 'relation' && f.collection && !names.has(f.collection)) {
          err(`config.yml: pole „${f.name}” w „${col.name}” wskazuje nieistniejącą kolekcję „${f.collection}”`);
        }
        if (f.fields) checkFields(f.fields);
      }
    };
    if (col.fields) checkFields(col.fields);
    for (const file of col.files || []) {
      if (file.file && !fs.existsSync(path.join(ROOT, file.file))) {
        err(`config.yml: brak pliku ${file.file}`);
      }
      if (file.fields) checkFields(file.fields);
    }
  }
} catch (e) {
  err(`public/admin/config.yml: błąd YAML – ${e.message}`);
}

// 2. Walidacja JSON-ów: menu, tagi, autorzy
try {
  const menu = JSON.parse(fs.readFileSync(path.join(ROOT, 'src/data/menu.json'), 'utf8'));
  if (!Array.isArray(menu) || menu.length === 0) err('src/data/menu.json: musi być niepustą tablicą');
} catch (e) {
  err(`src/data/menu.json: błąd JSON – ${e.message}`);
}

const authorsDir = path.join(ROOT, 'src/content/authors');
const tagsDir = path.join(ROOT, 'src/content/tags');
const postsDir = path.join(ROOT, 'src/content/posts');
const pagesDir = path.join(ROOT, 'src/content/pages');

const authors = listStems(authorsDir, '.json');
const tags = listStems(tagsDir, '.json');
const posts = listStems(postsDir, '.md');
const pages = listStems(pagesDir, '.md');

for (const slug of authors) {
  try {
    const data = JSON.parse(fs.readFileSync(path.join(authorsDir, `${slug}.json`), 'utf8'));
    if (!data.name) err(`authors/${slug}.json: brak pola name`);
  } catch (e) {
    err(`authors/${slug}.json: błąd JSON – ${e.message}`);
  }
}

for (const slug of tags) {
  try {
    const data = JSON.parse(fs.readFileSync(path.join(tagsDir, `${slug}.json`), 'utf8'));
    if (!data.name) err(`tags/${slug}.json: brak pola name`);
  } catch (e) {
    err(`tags/${slug}.json: błąd JSON – ${e.message}`);
  }
}

// 3. Relacje i WCAG we wpisach i stronach
const LEGACY_FB_ALLOWLIST = new Set([
  'spotkanie-autorskie-z-piotrem-okninskim-wokol-ksiazki-poetyckiej-pod-pyszczkiem',
]);

for (const slug of posts) {
  const fm = readFrontmatter(path.join(postsDir, `${slug}.md`));
  if (!fm) continue;

  const isMarkdown = fm.format !== 'html';
  if (isMarkdown && !fm.kind) {
    err(`posts/${slug}.md: wpis Markdown bez pola kind (issue/event/text) – nie będzie widoczny w kolekcjach CMS`);
  }

  if (fm.author && !authors.has(fm.author)) err(`posts/${slug}.md: nieznany author „${fm.author}”`);
  if (fm.coauthor && !authors.has(fm.coauthor)) err(`posts/${slug}.md: nieznany coauthor „${fm.coauthor}”`);
  if (fm.mainTag && !tags.has(fm.mainTag)) err(`posts/${slug}.md: nieznany mainTag „${fm.mainTag}”`);
  for (const t of fm.tags || []) {
    if (!tags.has(t)) err(`posts/${slug}.md: nieznany tag „${t}”`);
  }
  for (const field of ['prevPost', 'nextPost', 'releasePost', 'reviewPost', 'coauthorText']) {
    if (fm[field] && !posts.has(fm[field])) err(`posts/${slug}.md: nieznany ${field} „${fm[field]}”`);
  }
  for (const tile of fm.tiles || []) {
    if (!posts.has(tile.post)) err(`posts/${slug}.md: kafelek wskazuje nieistniejący wpis „${tile.post}”`);
    if (!tile.alt || !String(tile.alt).trim()) err(`posts/${slug}.md: kafelek „${tile.post}” bez opisu alt (WCAG)`);
  }
  for (const item of fm.readingOrder || []) {
    if (!posts.has(item)) err(`posts/${slug}.md: readingOrder zawiera nieistniejący wpis „${item}”`);
  }

  if (fm.featuredImage?.src) {
    const src = String(fm.featuredImage.src);
    if (/fbcdn\.net|fbsbx\.com/i.test(src)) {
      if (LEGACY_FB_ALLOWLIST.has(slug)) {
        warn(`posts/${slug}.md: zewnętrzny link z Facebooka (wygasa – warto podmienić na upload pliku)`);
      } else {
        err(`posts/${slug}.md: wygasający link z Facebooka w featuredImage – wgraj plik do CMS zamiast wklejać URL`);
      }
    }
    if (isMarkdown && (!fm.featuredImage.alt || !String(fm.featuredImage.alt).trim())) {
      if (LEGACY_FB_ALLOWLIST.has(slug)) {
        warn(`posts/${slug}.md: brak opisu alt w featuredImage (WCAG)`);
      } else {
        err(`posts/${slug}.md: brak opisu alt w featuredImage (WCAG 2.1 AA)`);
      }
    }
  }
}

for (const slug of pages) {
  const fm = readFrontmatter(path.join(pagesDir, `${slug}.md`));
  if (!fm) continue;
  if (fm.author && !authors.has(fm.author)) err(`pages/${slug}.md: nieznany author „${fm.author}”`);
  if (fm.parent && !pages.has(fm.parent)) err(`pages/${slug}.md: nieznany parent „${fm.parent}”`);
}

// 4. Kontrola wszystkich linków i obrazków w zbudowanym dist/
const distDir = path.join(ROOT, 'dist');
let checkedLinks = 0;
let checkedPages = 0;

if (fs.existsSync(distDir)) {
  const existsInDist = (url) => {
    let clean = url.split('#')[0].split('?')[0];
    try {
      clean = decodeURIComponent(clean);
    } catch {
      // zostaw bez dekodowania
    }
    const target = path.join(distDir, clean.replace(/^\/+/, ''));
    return (fs.existsSync(target) && fs.statSync(target).isFile())
      || fs.existsSync(path.join(target, 'index.html'));
  };

  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === 'admin') continue;
        walk(full);
      } else if (entry.name.endsWith('.html')) {
        checkedPages++;
        const html = fs.readFileSync(full, 'utf8');
        const rel = path.relative(distDir, full).replace(/\\/g, '/');
        for (const m of html.matchAll(/(?:href|src)="(\/[^"\/][^"]*)"/g)) {
          checkedLinks++;
          if (!existsInDist(m[1])) {
            err(`dist/${rel}: zepsuty odnośnik lub zasób ${m[1]}`);
          }
        }
      }
    }
  };
  walk(distDir);
} else {
  warn('Brak katalogu dist/ – pominięto kontrolę linków (uruchom najpierw npm run build).');
}

for (const w of warnings) console.warn(`UWAGA: ${w}`);
if (errors.length) {
  console.error(`\nZNALEZIONO BŁĘDY (${errors.length}):`);
  for (const e of errors.slice(0, 50)) console.error(`  - ${e}`);
  if (errors.length > 50) console.error(`  ... i jeszcze ${errors.length - 50}`);
  process.exit(1);
}

console.log(
  `OK: config.yml, ${posts.size} wpisów, ${pages.size} stron, ${tags.size} tagów, ${authors.size} osób autorskich`
  + (checkedPages ? `, ${checkedLinks} odnośników na ${checkedPages} stronach w dist/.` : '.'),
);
