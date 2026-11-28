import { useParams } from 'react-router-dom'
import Placeholder from './Placeholder.tsx'

export default function Room() {
  const { dayId } = useParams()
  return (
    <Placeholder eyebrow="2 Photos" title="The room">
      Who's in and their photos for day <code>{dayId}</code> — step 2.
    </Placeholder>
  )
}
