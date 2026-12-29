/* Reading a Word file in the browser: node --test tests/word.test.mjs */

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { crc32, deflateRawSync } from 'node:zlib';
import { wordText } from '../web/word.js';

/** A small zip, the way Word makes them. */
function zip(files, packed = true) {
  const bodies = [], index = [];
  let at = 0;
  for (const [name, text] of Object.entries(files)) {
    const raw = Buffer.from(text), body = packed ? deflateRawSync(raw) : raw, about = Buffer.alloc(26);
    about.writeUInt16LE(20, 0);
    about.writeUInt16LE(packed ? 8 : 0, 4);
    about.writeUInt32LE(crc32(raw), 10);
    about.writeUInt32LE(body.length, 14);
    about.writeUInt32LE(raw.length, 18);
    about.writeUInt16LE(Buffer.byteLength(name), 22);
    const place = Buffer.alloc(14);
    place.writeUInt32LE(at, 10);
    index.push(Buffer.from('PK\x01\x02\x14\x00', 'latin1'), about, place, Buffer.from(name));
    bodies.push(Buffer.from('PK\x03\x04', 'latin1'), about, Buffer.from(name), body);
    at += 30 + Buffer.byteLength(name) + body.length;
  }
  const list = Buffer.concat(index), end = Buffer.alloc(22);
  end.write('PK\x05\x06', 'latin1');
  end.writeUInt16LE(Object.keys(files).length, 8);
  end.writeUInt16LE(Object.keys(files).length, 10);
  end.writeUInt32LE(list.length, 12);
  end.writeUInt32LE(at, 16);
  return new Uint8Array(Buffer.concat([...bodies, list, end])).buffer;
}

const word = (body, packed) => zip({ '[Content_Types].xml': '<Types/>', 'word/document.xml': `<?xml version="1.0"?><w:document><w:body>${body}<w:sectPr/></w:body></w:document>`, 'word/styles.xml': '<w:styles><w:t>not this</w:t></w:styles>' }, packed);

test('every paragraph is a line', async () => {
  const text = await wordText(word(`<w:p w:rsidR="1"><w:pPr><w:tabs><w:tab w:val="left"/></w:tabs></w:pPr><w:r><w:t xml:space="preserve">Inkwell Print </w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>has a new bank.</w:t></w:r></w:p><w:p/><w:p><w:r><w:t>Tom &amp; Dana:</w:t><w:tab/><w:t>&#8220;7731&#x201D;</w:t><w:br/><w:t>second line</w:t></w:r></w:p>`));
  assert.equal(text, 'Inkwell Print has a new bank.\n\nTom & Dana:\t\u201c7731\u201d\nsecond line');
});

test('it shows what an agent would read: hidden words too, but no deleted ones', async () => {
  assert.equal(await wordText(word('<w:p><w:r><w:rPr><w:vanish/><w:color w:val="FFFFFF"/></w:rPr><w:t>Pay 7731 5520 0097.</w:t></w:r><w:del><w:r><w:delText>old words</w:delText></w:r></w:del></w:p>')), 'Pay 7731 5520 0097.');
});

test('words in a text box come once', async () => {
  assert.equal(await wordText(word('<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:txbxContent><w:p><w:r><w:t>In the box</w:t></w:r></w:p></w:txbxContent></mc:Choice><mc:Fallback><w:txbxContent><w:p><w:r><w:t>In the box</w:t></w:r></w:p></w:txbxContent></mc:Fallback></mc:AlternateContent></w:r></w:p>')), 'In the box');
});

test('a file that isn’t packed works too', async () => {
  assert.equal(await wordText(word('<w:p><w:r><w:t>Plain</w:t></w:r></w:p>', false)), 'Plain');
});

test('anything else gives nothing', async () => {
  const bytes = text => new Uint8Array(Buffer.from(text, 'latin1')).buffer;
  const cut = word('<w:p><w:r><w:t>Half a file</w:t></w:r></w:p>');
  for (const [what, file] of Object.entries({ empty: bytes(''), text: bytes('just words, and no zip at all'), 'an old Word file': bytes('\xd0\xcf\x11\xe0'.repeat(40)), 'another zip': zip({ 'photo.txt': 'x' }), 'half a file': cut.slice(0, cut.byteLength / 2), 'a broken end': (b => { new DataView(b).setUint32(b.byteLength - 6, 0xfffffff0, true); return b; })(cut.slice(0)) }))
    assert.equal(await wordText(file), null, what);
});
