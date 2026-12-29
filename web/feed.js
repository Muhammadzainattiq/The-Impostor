/* Where things come from: the server, or the recorded files beside this page. */

async function get(url) {
  const answer = await fetch(url, { headers: { accept: 'application/json' } });
  if (!answer.ok) throw new Error(`${url}: ${answer.status}`);
  return answer.json();
}

export const files = () => get('api/files').catch(() => get('recorded/files.json'));
export const scoreboard = () => get('recorded/index.json');
export const recorded = async number => (await get(`recorded/${String(number).padStart(2, '0')}.json`)).events;
export const now = () => get('api/now');
export const round = id => get(`api/rounds/${id}`);

/** Asks for a new round: who gets the file, and which one. Gives back its id, or throws with words for the visitor. */
export async function start(order) {
  let answer;
  try {
    answer = await fetch('api/rounds', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(order) });
  } catch { throw new Error('The server isn’t answering. The recorded rounds still work.'); }
  const body = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'That didn’t work. The recorded rounds still do.');
  return body.id;
}

/** Follows a round. If the connection drops, the browser calls again and gets the rows it missed. */
export function listen(id, after, { row, line }) {
  const source = new EventSource(`api/rounds/${id}/stream?after=${after}`);
  source.addEventListener('message', e => {
    const data = JSON.parse(e.data);
    if (data.kind === 'end') source.close();
    row(data);
  });
  source.addEventListener('line', e => line(JSON.parse(e.data).ahead));
  return () => source.close();
}
