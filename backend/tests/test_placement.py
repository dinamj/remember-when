"""The placement fixes after the venue call (services/placement.py): clear errors move by the smallest step, scenes
that look meant stay as they are."""
from services import placement


def test_prop_over_the_edge_moves_in_with_what_stands_on_it():
    props = [{"id": "table", "type": "table", "at": [5.6, 0], "rot": 0, "size": [1.2, 0.6]},
             {"id": "laptop", "type": "laptop", "at": [5.6, 0], "rot": 0, "on": "table"}]
    people = [{"name": "Mia", "at": [5.6, 0.6], "prop": "table"}]
    log = placement.fix(props, people, [12, 10])
    assert props[0]["at"][0] == 5.35 and props[1]["at"][0] == 5.35 and people[0]["at"][0] == 5.35   # 0.2 over + 0.05
    assert props[0]["at"][1] == 0 and len(log) == 1


def test_overlap_pushes_the_smaller_prop_out_by_the_shortest_way():
    props = [{"id": "sofa", "type": "sofa", "at": [0, 0], "rot": 0, "size": [2, 0.85]},
             {"id": "cooler", "type": "cooler", "at": [0.9, 0.1], "rot": 0}]
    placement.fix(props, [], [12, 10])
    assert props[0]["at"] == [0, 0]
    assert props[1]["at"] == [1.38, 0.1]   # right edge of the sofa 1.0 + half the cooler 0.325 + 0.05


def test_meant_arrangements_and_small_touches_stay():
    props = [
        {"id": "picnic", "type": "picnicTable", "at": [0, 0], "rot": 0},
        {"id": "chair", "type": "campingChair", "at": [0.5, 0.7], "rot": 180},            # a seat at the table
        {"id": "blanket", "type": "blanket", "at": [3, 0], "rot": 0, "size": [2, 1.5]},
        {"id": "cooler", "type": "cooler", "at": [3.2, 0.2], "rot": 0},                     # on the blanket
        {"id": "parasol", "type": "parasol", "at": [0, 0], "rot": 0},                       # in the table
        {"id": "bin", "type": "bin", "at": [-1.25, 0], "rot": 0},                           # 0.06 m into the table
        {"id": "stage", "type": "block", "at": [0, -3], "rot": 0, "size": [4, 0.5, 2]},
        {"id": "lectern", "type": "lectern", "at": [0, -3], "rot": 0, "on": "stage"},     # on the stage
        {"id": "tree", "type": "roundTree", "at": [5.75, 0], "rot": 0, "size": [1.2]},     # canopy over the edge
    ]
    before = [dict(p) for p in props]
    assert placement.fix(props, [], [12, 10]) == []
    assert props == before


def test_a_turned_prop_counts_with_its_turned_footprint():
    # a bench along z (rot 90): 1.6 m long north-south, so at z 4.5 on a 10 m deep plinth it sticks out 0.3 m
    props = [{"id": "bench", "type": "bench", "at": [0, 4.5], "rot": 90}]
    placement.fix(props, [], [12, 10])
    assert props[0]["at"] == [0, 4.15]
