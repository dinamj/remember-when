import { ApiError, startBuild, type BuildJob } from './api.ts'
import { cacheBuild } from './cache.ts'

/** Starts the day's build (the Room's confirm dialog, the Build screen's "Try again"). A build someone else started
 *  already (409) is followed instead. The job goes into this page load's cache, so the Build screen shows it at once. */
export async function beginBuild(dayId: string): Promise<BuildJob> {
  try {
    const job = await startBuild(dayId)
    cacheBuild(dayId, job)
    return job
  } catch (err) {
    const running = err instanceof ApiError ? (err.detail as { job?: BuildJob } | undefined)?.job : undefined
    if (!running) throw err
    cacheBuild(dayId, running)
    return running
  }
}
