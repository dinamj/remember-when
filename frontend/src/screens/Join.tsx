import { useParams } from 'react-router-dom'
import Placeholder from './Placeholder.tsx'

export default function Join() {
  const { dayId } = useParams()
  return (
    <Placeholder eyebrow="2 Photos" title="Join the day">
      Add yourself to day <code>{dayId}</code> — step 2.
    </Placeholder>
  )
}
