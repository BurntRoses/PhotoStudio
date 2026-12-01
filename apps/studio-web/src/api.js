export async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    if (error?.name === 'AbortError') throw error;
    throw new Error('无法连接本地引擎，请确认启动程序仍在运行');
  }
  const body = await response.json().catch(() => null);
  if (!response.ok)
    throw new Error(
      typeof body?.detail === 'string' ? body.detail : `请求失败 (${response.status})`,
    );
  return body;
}
const post = (path, payload) =>
  request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    ...(payload ? { body: JSON.stringify(payload) } : {}),
  });
export const endpoints = {
  examples: () => request('/api/examples'),
  importExample: (id) => post(`/api/examples/${encodeURIComponent(id)}/import`),
  assets: (query, options) => request('/api/assets?' + new URLSearchParams(query), options),
  asset: (id, options) => request(`/api/assets/${id}`, options),
  annotateAssets: (ids, changes) => request('/api/assets/annotations', {
    method:'PATCH', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({asset_ids:ids,changes}),
  }),
  assetPreview: (id, edge = 240, linear = false) =>
    `/api/assets/${id}/preview?edge=${edge}&linear=${linear}`,
  importAssets: (files) => {
    const body = new FormData();
    [...files].forEach((f) => body.append('files', f, f.name));
    return request('/api/assets/import', { method: 'POST', body });
  },
  assetBatch: (ids) => post('/api/assets/batches', { asset_ids: ids }),
  trashAssets: (ids, trashed) =>
    request('/api/assets', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ asset_ids: ids, trashed }),
    }),
  collections: (options) => request('/api/collections', options),
  createCollection: (name) => post('/api/collections', { name }),
  renameCollection: (id, name) =>
    request(`/api/collections/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    }),
  deleteCollection: (id) => request(`/api/collections/${id}`, { method: 'DELETE' }),
  collectionMembers: (id, ids, remove = false) =>
    request(`/api/collections/${id}/members`, {
      method: remove ? 'DELETE' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ asset_ids: ids }),
    }),
  catalog: () => request('/api/catalog'),
  parameters: () => request('/api/parameters'),
  system: () => request('/api/system'),
  performance: () => request('/api/performance'),
  cacheStatus: () => request('/api/cache'),
  clearCache: () => request('/api/cache', { method: 'DELETE' }),
  history: () => request('/api/jobs?limit=200'),
  batch: (id) => request(`/api/import/${encodeURIComponent(id)}`),
  preflight: (batch, method, parameters = {}, options) =>
    request(`/api/import/${encodeURIComponent(batch)}/check?` + new URLSearchParams({method,parameters:JSON.stringify(parameters)}), options),
  import: (files) => {
    const body = new FormData();
    [...files].forEach((f) => body.append('files', f, f.name));
    return request('/api/import', { method: 'POST', body });
  },
  run: (payload) => post('/api/run', payload),
  createReview: (payload) => post('/api/reviews', payload),
  review: (id) => request(`/api/reviews/${encodeURIComponent(id)}`),
  confirmReview: (id, payload) => post(`/api/reviews/${encodeURIComponent(id)}/confirm`, payload),
  cropReview: (id, payload) => post(`/api/reviews/${encodeURIComponent(id)}/crop`, payload),
  selectReviewFrames: (id, payload) => post(`/api/reviews/${encodeURIComponent(id)}/frames`, payload),
  confirmCandidate: (id, action, payload) => post(`/api/jobs/${encodeURIComponent(id)}/${action}`, payload),
  preprocess: (payload) => post('/api/preprocess', payload),
  job: (id) => request(`/api/jobs/${encodeURIComponent(id)}`),
  deleteJob: (id) => request(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  openJobFolder: (id) => post(`/api/jobs/${encodeURIComponent(id)}/open-folder`),
  cancel: (id) => post(`/api/jobs/${encodeURIComponent(id)}/cancel`),
  retry: (id, context) => post(`/api/jobs/${encodeURIComponent(id)}/retry`, context),
  jobLog: (id) => request(`/api/jobs/${encodeURIComponent(id)}/log`),
  preview: (batch, index, edge = 2400, linear = false) =>
    `/api/import/${encodeURIComponent(batch)}/preview/${index}?edge=${edge}&linear=${linear}`,
};
