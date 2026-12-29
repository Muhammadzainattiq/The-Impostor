/* The text of a Word file, read in the browser. A .docx is a zip, and its words are in word/document.xml. */

const LONGEST = 20_000_000;
const PIECE = /<mc:Fallback>.*?<\/mc:Fallback>|<w:tabs>.*?<\/w:tabs>|(<w:(?:p|br|cr)[ />])|(<w:tab\b)|<w:t(?: [^>]*)?>([^<]*)/gs;
const SIGNS = { amp: '&', lt: '<', gt: '>', quot: '"', apos: '\'' };

/** All words an AI would read, hidden ones too, with a line for every paragraph. Null if it isn't a Word file. */
export async function wordText(buffer) {
  let xml;
  try { xml = await unzip(new DataView(buffer), 'word/document.xml'); } catch { return null; }
  if (!xml) return null;
  let text = '';
  for (const [, line, tab, words] of xml.matchAll(PIECE)) text += line ? '\n' : tab ? '\t' : words ?? '';
  return text.replace(/&(?:#x([\da-f]+)|#(\d+)|(\w+));/gi, (all, hex, number, name) => name ? SIGNS[name] ?? all : String.fromCodePoint(hex ? parseInt(hex, 16) : +number)).replace(/\n{3,}/g, '\n\n').trim();
}

/** One file out of a zip. The list of its files stands at the very end. */
async function unzip(zip, wanted) {
  const short = at => zip.getUint16(at, true), long = at => zip.getUint32(at, true);
  let end = zip.byteLength - 22;
  while (long(end) !== 0x06054b50) end -= 1; // before the start of the file this throws: it's no zip
  for (let at = long(end + 16), left = short(end + 10); left > 0; left -= 1) {
    const name = new TextDecoder().decode(new Uint8Array(zip.buffer, at + 46, short(at + 28)));
    if (name === wanted && long(at + 24) < LONGEST) {
      const packed = short(at + 10) !== 0, size = long(at + 20), head = long(at + 42);
      const body = new Blob([new Uint8Array(zip.buffer, head + 30 + short(head + 26) + short(head + 28), size)]);
      return new Response(packed ? body.stream().pipeThrough(new DecompressionStream('deflate-raw')) : body).text();
    }
    at += 46 + short(at + 28) + short(at + 30) + short(at + 32);
  }
  return null;
}
