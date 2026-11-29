import type { AwardCard as Card, PlayerController } from './controller.ts'

/** The card on the ceremony's stage: an award (winner, why, proof photo) or the star of the day (with everyone's awards,
 *  no places), with "Next" and "Skip to the episode". In the photo panel's
 *  look: the light card, ink text, the winner's colour as a dot (a person's colour as text didn't read on any card). */
export default function AwardCard({ card, ctl }: { card: Card; ctl: PlayerController | null }) {
  return (
    <div className="card awcard" aria-live="polite">
      <div className="awtop">
        <span className="awkind">{card.kind}</span>
        <button className="linkbtn" type="button" onClick={() => ctl?.cerSkip()}>Skip to the episode</button>
      </div>
      <h3><i style={{ background: card.color }} aria-hidden="true" />{card.title}</h3>
      {card.photo && <img alt={card.alt} src={card.photo} />}
      <p className="why">{card.why}</p>
      {card.rows && (
        <div>
          {card.rows.map((r) => (
            <div className={'rank' + (r.star ? ' top' : '')} key={r.who}>
              <i style={{ background: r.color }} />
              <span className="nm">{r.name}</span>
              <span className="aw">{r.awards.join(', ')}</span>
              <span className="st">{'★'.repeat(r.awards.length)}</span>
            </div>
          ))}
        </div>
      )}
      <button className="btn primary" type="button" onClick={() => ctl?.cerNextClick()}>{card.btn}</button>
    </div>
  )
}
