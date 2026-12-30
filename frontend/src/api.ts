export type Product = { id:number; name:string; brand:string; category_id:number|null; category:string; unit:string; price:number; active:boolean; image_data?:string|null }
export type Item = { id:number; product_id?:number|null; name:string; category:string; quantity:number; unit_price:number; subtotal:number }
export type Purchase = { id:number; date:string; note:string; total:number; items:Item[] }
export type Summary = { total:number; entries:number; milk_quantity:number; days:number; average_daily:number; highest_day:{date:string;total:number}|null;
  products:{name:string;quantity:number;total:number}[]; categories:{name:string;total:number}[]; daily:{date:string;total:number}[] }
const REQUEST_TIMEOUT_MS = 25000
const GET_RETRY_DELAYS_MS = [1500, 3000]
const RETRYABLE_STATUSES = new Set([502, 503, 504])
const inFlightGets = new Map<string, Promise<unknown>>()

const sleep = (ms: number) => new Promise(resolve => window.setTimeout(resolve, ms))

type ApiError = Error & { status?: number; retryable?: boolean }

async function requestOnce<T>(path:string, method:string, body?:unknown): Promise<T> {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS)

  try {
    const res = await fetch('/api' + path, {
      method,
      headers: {'Content-Type':'application/json'},
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal
    })

    const data = await res.json().catch(() => null)

    if (!res.ok) {
      const retryable = RETRYABLE_STATUSES.has(res.status)
      const err: ApiError = new Error(
        typeof data?.detail === 'string'
          ? data.detail
          : retryable
            ? 'Server is waking up. Please try again in a moment.'
            : 'Something went wrong. Check the values and try again.'
      )
      err.status = res.status
      err.retryable = retryable
      throw err
    }

    if (data === null) {
      throw new Error('Server returned an invalid response.')
    }

    return data as T
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') {
      const err: ApiError = new Error('Server took too long to respond. Please try again.')
      err.retryable = true
      throw err
    }
    if (error instanceof TypeError) {
      const err: ApiError = new Error('Unable to connect to the server. Check your internet connection.')
      err.retryable = true
      throw err
    }
    throw error
  } finally {
    window.clearTimeout(timeout)
  }
}

async function call<T>(path:string, method='GET', body?:unknown): Promise<T> {
  const isGet = method === 'GET'
  if (isGet) {
    const existing = inFlightGets.get(path)
    if (existing) return existing as Promise<T>
  }

  let promise!: Promise<T>
  promise = (async () => {
    try {
      const maxRetries = isGet ? GET_RETRY_DELAYS_MS.length : 0
      for (let attempt = 0; attempt <= maxRetries; attempt++) {
        try {
          return await requestOnce<T>(path, method, body)
        } catch (error) {
          const retryable = Boolean((error as ApiError)?.retryable)
          if (!retryable || attempt === maxRetries) throw error
          await sleep(GET_RETRY_DELAYS_MS[attempt])
        }
      }
      throw new Error('Something went wrong. Check the values and try again.')
    } finally {
      if (isGet && inFlightGets.get(path) === promise) {
        inFlightGets.delete(path)
      }
    }
  })()

  if (isGet) inFlightGets.set(path, promise)
  return promise
}
export const api = {
  get:<T,>(p:string)=>call<T>(p), post:<T,>(p:string,b:unknown)=>call<T>(p,'POST',b),
  put:<T,>(p:string,b:unknown)=>call<T>(p,'PUT',b), del:<T,>(p:string)=>call<T>(p,'DELETE'),
}
export const inr = (n:number)=> '₹'+n.toLocaleString('en-IN',{minimumFractionDigits:n%1?2:0,maximumFractionDigits:2})
export const iso = (d:Date)=> `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`
export const dmy = (s:string)=> s.split('-').reverse().join('/')
