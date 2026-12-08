import { useRef } from 'react'
import { useSearchParams } from 'react-router-dom'

// Router search-param setters do not queue functional updates like setState.
// Retain the latest submitted parameters so quick search/filter changes merge.
export function useWorkspaceSearchParams() {
  const [params, setParams] = useSearchParams()
  const rendered = useRef(params)
  const latest = useRef(params)
  if (rendered.current !== params) {
    rendered.current = params
    latest.current = params
  }
  const update = (value, options) => {
    const next = typeof value === 'function' ? value(new URLSearchParams(latest.current)) : value
    latest.current = new URLSearchParams(next)
    setParams(latest.current, options)
  }
  return [params, update]
}
