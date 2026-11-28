import { useParams } from 'react-router-dom'
import Placeholder from './Placeholder.tsx'

export default function Player() {
  const { dayId } = useParams()
  return (
    <Placeholder eyebrow="4 Relive" title="Relive the day">
      The replay of day <code>{dayId}</code> — step 5.
    </Placeholder>
  )
}
