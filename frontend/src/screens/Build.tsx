import { useParams } from 'react-router-dom'
import Placeholder from './Placeholder.tsx'

export default function Build() {
  const { dayId } = useParams()
  return (
    <Placeholder eyebrow="3 Build" title="Build the day">
      Building day <code>{dayId}</code> with the pipeline — step 4.
    </Placeholder>
  )
}
