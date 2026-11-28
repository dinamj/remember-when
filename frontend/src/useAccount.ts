import { useSyncExternalStore } from 'react'
import { accountState, subscribeAccount } from './session.ts'

/** The login behind the app and a notice after coming back from Google (session.ts); account null in the local backend. */
export function useAccount() {
  return useSyncExternalStore(subscribeAccount, accountState)
}
