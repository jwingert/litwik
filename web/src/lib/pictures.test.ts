// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import { remoteHost, remoteNote, withoutRemotePictures } from './pictures';

const HERE = 'http://127.0.0.1:8765';

describe('remoteHost', () => {
  it('names the site of a picture kept elsewhere', () => {
    expect(remoteHost('https://example.org/a/plot.png', HERE)).toBe('example.org');
    expect(remoteHost('  HTTP://cdn.example.org:8080/x.jpg ', HERE)).toBe('cdn.example.org:8080');
    expect(remoteHost('//example.org/x.png', HERE)).toBe('example.org');
  });

  it("is none for a picture the app holds itself: a file of the document, the app's own address, a data: picture", () => {
    for (const src of ['figures/plot.png', '/api/wikis/ac/documents/draft/file?path=figures%2Fplot.png', `${HERE}/api/wikis/ac/asset/x.jpg`, 'data:image/png;base64,AAAA', 'blob:http://127.0.0.1:8765/1-2', '']) {
      expect(remoteHost(src, HERE), src).toBeNull();
    }
  });

  it('takes the same host on another port, or over another scheme, for another site', () => {
    expect(remoteHost('http://127.0.0.1:9999/x.png', HERE)).toBe('127.0.0.1:9999');
    expect(remoteHost('https://127.0.0.1:8765/x.png', HERE)).toBe('127.0.0.1:8765');
  });

  it('calls an address that cannot be read another site, never the app', () => {
    expect(remoteHost('http://[bad/x.png', HERE)).toBe('another site');
  });
});

describe('remoteNote', () => {
  it('says where the picture is, and what it showed when that is known', () => {
    expect(remoteNote('example.org')).toBe('[picture on example.org not brought in]');
    expect(remoteNote('example.org', ' A blue plot ')).toBe('[picture on example.org not brought in: A blue plot]');
  });
});

describe('withoutRemotePictures', () => {
  it('gives pasted text with no picture, or with only its own pictures, back as it was', () => {
    const text = '<p>Plain <b>text</b>.</p>';
    expect(withoutRemotePictures(text, HERE)).toBe(text);
    const own = '<p>Before <img src="data:image/png;base64,AAAA" alt="x"> after</p><figure><img src="figures/a.png"><figcaption>Mine.</figcaption></figure>';
    expect(withoutRemotePictures(own, HERE)).toBe(own);
  });

  it('puts a note in the text where a picture from another site stood', () => {
    const out = withoutRemotePictures('<p>Before <img src="https://example.org/plot.png" alt="A plot"> after.</p>', HERE);
    expect(out).toBe('<p>Before [picture on example.org not brought in: A plot] after.</p>');
    expect(out).not.toContain('<img');
  });

  it('makes a figure from another site a line of text that keeps its caption', () => {
    const out = withoutRemotePictures('<p>One.</p><figure><img src="//cdn.example.org/f1.png"><figcaption>Figure 1. Rates.</figcaption></figure><p>Two.</p>', HERE);
    expect(out).toBe('<p>One.</p><p>[picture on cdn.example.org not brought in] Figure 1. Rates.</p><p>Two.</p>');
  });

  it("leaves the document's own pictures in place beside one that is taken out", () => {
    const out = withoutRemotePictures('<p><img src="figures/a.png"><img src="https://example.org/b.png"></p>', HERE);
    expect(out).toBe('<p><img src="figures/a.png">[picture on example.org not brought in]</p>');
  });

  it('writes the note as text, whatever the picture called itself', () => {
    const out = withoutRemotePictures('<p><img src="https://example.org/b.png" alt="<script>alert(1)</script>"></p>', HERE);
    expect(out).not.toContain('<script>');
    expect(out).toContain('&lt;script&gt;');
  });
});
