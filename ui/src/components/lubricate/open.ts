import { createStore } from '../../lib/store'
import type { LubricateJob } from '../../state/lubricate'

/** The job whose dialog is open, over whichever page opened it. */
export const openJob = createStore<LubricateJob | null>(null)
