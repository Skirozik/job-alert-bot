// IndexedDB persistence for the replica. Browser only; every call is safe to
// make when storage is unavailable (private mode, a blocked origin, Safari
// clearing site data): it then behaves as an empty store and the dashboard
// bootstraps from the server as on a first visit.
//
// One record, one key. The snapshot is stored as a JSON string rather than
// as a structured clone: reading one 5 MB string and parsing it is faster
// than cloning 8,000 small objects back out of the store, and it is what the
// boot path waits on.
import type { ReplicaSnapshot } from './replicaState'

const DB_NAME = 'job-dashboard'
const STORE = 'replica'
const KEY = 'snapshot'
/** A snapshot larger than this is not persisted. The working set is about
 *  5-6 MB today; this is a guard against a bug storing descriptions. */
const MAX_BYTES = 24 * 1024 * 1024

function open(): Promise<IDBDatabase | null> {
  return new Promise((resolve) => {
    try {
      if (typeof indexedDB === 'undefined') return resolve(null)
      const req = indexedDB.open(DB_NAME, 1)
      req.onupgradeneeded = () => { req.result.createObjectStore(STORE) }
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => resolve(null)
      req.onblocked = () => resolve(null)
    } catch {
      resolve(null)
    }
  })
}

function withStore<T>(mode: IDBTransactionMode, fn: (store: IDBObjectStore) => IDBRequest<T>): Promise<T | null> {
  return open().then((db) => new Promise<T | null>((resolve) => {
    if (!db) return resolve(null)
    try {
      const tx = db.transaction(STORE, mode)
      const req = fn(tx.objectStore(STORE))
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => resolve(null)
      tx.oncomplete = () => db.close()
      tx.onabort = () => { db.close(); resolve(null) }
    } catch {
      db.close()
      resolve(null)
    }
  }))
}

export async function readReplica(): Promise<ReplicaSnapshot | null> {
  const raw = await withStore<unknown>('readonly', (s) => s.get(KEY))
  if (typeof raw !== 'string') return null
  try {
    return JSON.parse(raw) as ReplicaSnapshot
  } catch {
    return null
  }
}

/** Returns the byte length written, or 0 when nothing was. */
export async function writeReplica(snap: ReplicaSnapshot): Promise<number> {
  const raw = JSON.stringify(snap)
  if (raw.length > MAX_BYTES) return 0
  const ok = await withStore('readwrite', (s) => s.put(raw, KEY))
  return ok === null ? 0 : raw.length
}

/** On sign-out and on sign-in. The replica is one person's job search; it
 *  must not outlive their session on a shared browser. */
export async function clearReplica(): Promise<void> {
  await withStore('readwrite', (s) => s.clear())
}
