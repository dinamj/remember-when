import type { AwardCard as Card, PlayerController } from './controller.ts'

/** The card on the ceremony's stage: an award (winner, why, proof photo) or the final ranking, with "Next" and "Skip to
 *  the episode". */
export default function AwardCard({ card, ctl }: { card: Card; ctl: PlayerController | null }) {
  return (
    <div className="awcard" aria-live="polite">
      <div className="awtop">
        <span className="awkind">{card.kind}</span>
        <button className="linkbtn" type="button" onClick={() => ctl?.cerSkip()}>Skip to the episode</button>
      </div>
      <div>
        <h3 style={{ color: card.color }}>{card.title}</h3>
        <div className="why">{card.why}</div>
        {card.photo && <img alt={card.alt} src={card.photo} />}
        {card.rows && (
          <div>
            {card.rows.map((r) => (
              <div className="rank" key={r.who}>
                <span className="pl">{r.place}</span>
                <i style={{ background: r.color }} />
                <span>{r.name}</span>
                <span className="st">{'★'.repeat(r.stars)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
      <button className="btn primary" type="button" onClick={() => ctl?.cerNextClick()}>{card.btn}</button>
    </div>
  )
}
