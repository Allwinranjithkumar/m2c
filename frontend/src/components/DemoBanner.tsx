import { DEMO, DEMO_RECORDED } from '../api'

export function DemoBanner() {
  if (!DEMO) return null
  return (
    <div className="border-b border-line bg-warn-soft px-4 py-2 text-[13px] text-ink md:px-7">
      Read-only demo. Every result shown was recorded{DEMO_RECORDED ? ` on ${DEMO_RECORDED}` : ''} from a running m2c server with MATLAB R2023a
      and clang 22.1.8. Running a conversion, validation or optimization needs your own server; those buttons are refused here.
    </div>
  )
}
