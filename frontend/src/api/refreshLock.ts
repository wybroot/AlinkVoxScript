// Plain HTTP on a LAN may not offer Web Locks. Store only a short lease,
// never credentials, in an atomic IndexedDB read/write transaction.
function lease(db: IDBDatabase, id: string, release = false) {
  return new Promise<boolean>((resolve, reject) => {
    const tx = db.transaction('leases', 'readwrite')
    const store = tx.objectStore('leases')
    const read = store.get('refresh')
    let acquired = false
    read.onsuccess = () => {
      const current = read.result
      if (release) {
        if (current?.id === id) store.delete('refresh')
      } else if (!current || current.until <= Date.now()) {
        store.put({ id, until: Date.now() + 20000 }, 'refresh')
        acquired = true
      }
    }
    tx.oncomplete = () => resolve(acquired)
    tx.onabort = () => reject(tx.error)
  })
}

export async function withRefreshLock(run: () => Promise<void>) {
  if (globalThis.navigator?.locks)
    return navigator.locks.request('voice-session-refresh', run)
  if (typeof indexedDB === 'undefined') return run()
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open('voice-session-sync', 1)
    request.onupgradeneeded = () => request.result.createObjectStore('leases')
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
  const id = crypto.getRandomValues(new Uint32Array(4)).join('-')
  try {
    while (!(await lease(db, id)))
      await new Promise((resolve) => setTimeout(resolve, 100))
    await run()
  } finally {
    try {
      await lease(db, id, true)
    } finally {
      db.close()
    }
  }
}
