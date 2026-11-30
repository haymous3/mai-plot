import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

// SCRUM-255: the site fonts ship inside the repo. `next/font/google` downloaded
// them from Google on EVERY build, and when that download failed (Vercel's
// builders, our CI runners) the whole build failed with it.

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const FONTS_CSS = join(WEB, 'app', 'fonts.css');

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    // Tests are skipped: this file names the import it is guarding against.
    return /\.(ts|tsx|css)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [full] : [];
  });
}

type Face = { family: string; urls: string[]; range: string };

function fontFaces(css: string): Face[] {
  return [...css.matchAll(/@font-face\s*\{([^}]*)\}/g)].map(([, body]) => ({
    family: /font-family:\s*['"]?([^'";]+)/.exec(body)?.[1] ?? '',
    urls: [...body.matchAll(/url\(\s*['"]?([^'")]+)['"]?\s*\)/g)].map((m) => m[1]),
    range: /unicode-range:\s*([^;]+)/.exec(body)?.[1] ?? 'U+0-10FFFF',
  }));
}

/** True when a CSS unicode-range (`u+00??`, `u+0100-02ba`, `u+20ab`) covers `cp`. */
function covers(range: string, cp: number): boolean {
  return range.split(',').some((part) => {
    const spec = part.trim().replace(/^u\+/i, '');
    const [lo, hi] = spec.includes('?')
      ? [spec.replace(/\?/g, '0'), spec.replace(/\?/g, 'f')]
      : spec.split('-').concat(spec.split('-').slice(-1)).slice(0, 2);
    return parseInt(lo, 16) <= cp && cp <= parseInt(hi, 16);
  });
}

describe('self-hosted fonts', () => {
  it('nothing downloads fonts from Google at build time', () => {
    const offenders = sourceFiles(join(WEB, 'app'))
      .concat(sourceFiles(join(WEB, 'lib')))
      // A quoted module specifier: an import/require, not prose in a comment.
      .filter((f) => /['"]next\/font\/google['"]/.test(readFileSync(f, 'utf8')))
      .map((f) => relative(WEB, f));
    expect(offenders).toEqual([]);
  });

  it('the root layout loads the self-hosted font stylesheet', () => {
    const layout = readFileSync(join(WEB, 'app', 'layout.tsx'), 'utf8');
    expect(layout).toMatch(/import ['"]\.\/fonts\.css['"]/);
  });

  it('every font file the stylesheet points at is in the repo', () => {
    const faces = fontFaces(readFileSync(FONTS_CSS, 'utf8'));
    const files = faces.flatMap((f) => f.urls).filter((u) => !u.startsWith('local('));
    expect(files.length).toBeGreaterThan(0);
    for (const url of files) {
      expect(existsSync(join(WEB, 'app', url)), url).toBe(true);
    }
  });

  it('defines the two variables Tailwind reads', () => {
    const css = readFileSync(FONTS_CSS, 'utf8');
    expect(css).toMatch(/--font-sans:\s*['"]Archivo['"]/);
    expect(css).toMatch(/--font-display:\s*['"]Fraunces['"]/);
  });

  // ₦ is in Google's latin-EXT subset and Yoruba's ẹ/ọ in its vietnamese one,
  // not in plain latin: drop either file and prices or names silently render
  // in a fallback system font.
  it.each([
    ['₦ (naira sign)', 0x20a6],
    ['ẹ (Yoruba e with dot below)', 0x1eb9],
    ['ọ (Yoruba o with dot below)', 0x1ecd],
    ['ṣ (Yoruba s with dot below)', 0x1e63],
    ['A', 0x41],
  ])('both families cover %s', (_label, cp) => {
    const faces = fontFaces(readFileSync(FONTS_CSS, 'utf8'));
    for (const family of ['Archivo', 'Fraunces']) {
      const hit = faces.some((f) => f.family === family && f.urls.length && covers(f.range, cp));
      expect(hit, `${family} has no face covering U+${cp.toString(16)}`).toBe(true);
    }
  });
});
