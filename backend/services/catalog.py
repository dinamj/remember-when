"""The prop catalog: every prop type a scene may use, with a description for the prompts.

Every type has a builder in the app's scene kit (frontend/src/three/sceneKit.ts, PROPS).
Also the master palette's colour names (load_palette), which the prompts offer for props and clothes.
"""
import re

from . import REPO

CATALOG = {
    # generic
    "block": "A solid box: stage tiers, podiums, crates, plinths, sculptures, any solid block. size = [width, height, depth] in m. "
             "Not for terraces people stand on (deck) or railings and fences (railing).",
    "deck": "A raised platform people stand or sit on: terrace, viewing deck, boardwalk, pier platform. Wooden boards "
            "(color wood, bark) or paving (stone, silver). size = [width, height, depth] in m, height usually 0.2-1.2. "
            "rails = the sides with a railing ('front', 'back', 'left', 'right'; front is the side rot faces); a deck "
            "higher than 0.3 m gets steps on its front.",
    "railing": "A see-through metal railing, balustrade or fence: posts and rails, about 1 m high. size = [length] in m; "
               "it runs left-right as seen from its front (rot 0: east-west). height in m. color = the metal.",
    # indoor
    "seatBlock": "Rows of identical chairs (audience seating). cols = chairs per row, rows = number of rows, "
                 "pitch = [chair spacing, row spacing] in m, rot = direction the seated people face. seated = 'all' if mostly occupied.",
    "chair": "A single loose chair.",
    "lectern": "A speaker's desk / podium with a microphone.",
    "screen": "A big display on a floor stand. size = [display width, display height] in m. slide = {title, subtitle}.",
    "speakerColumn": "A tall column loudspeaker on a bass box (PA speaker).",
    "sofa": "A sofa or couch. size = [width, depth] in m.",
    "loungeChair": "A small upholstered armchair or shell chair.",
    "table": "A table. shape 'rect' with size = [width, depth], or 'round' with size = [radius]. height in m.",
    "sideTable": "A small round side or coffee table (about 0.5 m high).",
    "highTable": "A standing-height bar table (about 1.05 m high). size = [width, depth].",
    "laptop": "An open laptop, usually on a table (use 'on').",
    "plant": "A potted plant. size = [scale], 1 is about 1.5 m tall.",
    "signStand": "A small sign or QR code panel on a pole.",
    "personStanding": "A standing stranger (filler, no name).",
    # food places and shops (not built yet)
    "bistroTable": "A small round outdoor café table with two to four folding chairs. color = table colour.",
    "counter": "A shop or bakery counter, often with a glass display case of pastries. size = [width, height, depth].",
    "wallShelf": "Shelves against where a wall would be, with bread, goods or bottles. size = [width, height, depth]. Walls themselves are never shown.",
    "shopWindow": "The front of a shop as a low strip on the edge of the plinth: shop window frame and door, no wall above 1 m. size = [width, height].",
    # outdoor
    "kettleGrill": "A round charcoal kettle grill on legs.",
    "picnicTable": "A wooden picnic table with attached benches.",
    "campingChair": "A folding camping chair.",
    "cooler": "A cool box.",
    "blanket": "A picnic blanket on the ground. size = [width, depth].",
    "bench": "A park bench.",
    "parasol": "A standing sun umbrella.",
    "bicycle": "A parked bicycle.",
    "roundTree": "A deciduous tree. size = [scale], 1 is about 4 m tall.",
    "conifer": "A conifer tree. size = [scale].",
    "bush": "A bush.",
    "rock": "A rock or boulder.",
    "reeds": "A clump of reeds at the water's edge.",
    "jetty": "A wooden jetty or boardwalk over water. size = [width, length].",
    "rowingBoat": "A small rowing boat, in the water or moored at a jetty.",
    "streetLamp": "A street lamp.",
    "barStool": "A bar stool.",
    "aFrameSign": "A folding A-frame sign or chalkboard on the pavement.",
    "planter": "A planter box with plants. size = [width, depth].",
    "bin": "A rubbish bin.",
    "firePit": "A fire pit or campfire.",
    "tent": "A small dome tent.",
    "volleyballNet": "A volleyball net between two poles. size = [length].",
    "ball": "A ball (beach ball, football, volleyball). size = [diameter].",
    "stringLights": "A string of light bulbs between two poles. size = [length].",
}

BUILT = set(CATALOG)   # the app's scene kit builds every type

GROUND = ["floor", "carpet", "grass", "sand", "pavement", "gravel", "forest floor"]
EDGE_KINDS = ["water", "tree line", "street", "building front", "fence or hedge", "open"]


def prompt_list():
    return "\n".join(f"- {k}: {v}" for k, v in CATALOG.items())


def load_palette():
    """Master palette names, hex and typical use, read from shared/palette.js. Without violet (app UI only)."""
    src = (REPO / "shared/palette.js").read_text()
    out = []
    for name, hexv, note in re.findall(r"^\s*(\w+):\s*0x([0-9a-fA-F]{6}),\s*(?://\s*(.*))?$", src, re.M):
        if name == "violet":
            continue
        out.append((name, "#" + hexv.lower(), (note or "").replace("(new)", "").strip()))
    return out
