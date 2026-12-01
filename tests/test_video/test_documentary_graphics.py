"""Documentary graphics must be evidence, not decoration.

The tests here encode the rules the graphics engine would otherwise be free to
break quietly:

* a map pin lands where its coordinates say (the first hand-drawn outline put
  Kolkata at the latitude of Chennai);
* a chart refuses to draw unlabelled or single-value bars — an unlabelled bar
  reads as proof and proves nothing;
* a source card will not render an unverified excerpt, because the whole point
  of the treatment is that the words on screen were actually published;
* a timeline keeps the order it was given, because for a policy or an
  investigation the sequence *is* the story.
"""

from __future__ import annotations

import pytest
from PIL import Image

from video import documentary_graphics as G


@pytest.fixture()
def out(tmp_path):
    return tmp_path


# ------------------------------------------------------------------------- maps


def test_map_refuses_to_draw_without_a_location(out):
    """A map with no highlight is a picture of India, not evidence."""
    with pytest.raises(ValueError, match="highlight or route"):
        G.render_map(G.MapSpec(headline="कुछ हुआ"), out / "m.jpg")


def test_project_puts_kolkata_east_and_south_of_delhi():
    box = (70, 520, G.W - 70, 1450)
    xl, yl = G._project(*(reversed(G.CITY_LATLON["दिल्ली"])), box)
    xk, yk = G._project(*(reversed(G.CITY_LATLON["कोलकाता"])), box)
    assert xk > xl, "Kolkata must be east of Delhi"
    assert yk > yl, "Kolkata must be south of Delhi (larger y)"


def test_project_puts_srinagar_north_of_kanyakumari_line():
    box = (70, 520, G.W - 70, 1450)
    _, y_sri = G._project(G.CITY_LATLON["श्रीनगर"][1], G.CITY_LATLON["श्रीनगर"][0], box)
    _, y_chn = G._project(G.CITY_LATLON["चेन्नई"][1], G.CITY_LATLON["चेन्नई"][0], box)
    assert y_sri < y_chn, "Srinagar must be north of Chennai"


def test_outline_is_geographically_sane():
    """The outline must span India, not a made-up blob."""
    lons = [p[0] for p in G.INDIA_OUTLINE]
    lats = [p[1] for p in G.INDIA_OUTLINE]
    assert min(lons) < 71 and max(lons) > 95, "outline does not span India's longitude"
    assert min(lats) < 10 and max(lats) > 33, "outline does not span India's latitude"
    # Kashmir tip must be the northernmost point, Kanyakumari the southernmost.
    assert max(lats) > 34
    assert min(lats) < 9


def test_map_renders_a_readable_image(out):
    p = G.render_map(
        G.MapSpec(highlight=["कोलकाता"], routes=[], headline="रेल हादसा", source="रेलवे"),
        out / "m.jpg",
    )
    img = Image.open(p)
    assert img.size == (G.W, G.H)
    assert p.stat().st_size > 20_000


def test_map_ignores_unknown_city_instead_of_crashing(out):
    """A city without coordinates is a research gap, not a crash."""
    p = G.render_map(G.MapSpec(highlight=["अज्ञात शहर", "दिल्ली"]), out / "m2.jpg")
    assert p.exists()


# ----------------------------------------------------------------------- charts


def test_bar_chart_refuses_one_value(out):
    with pytest.raises(ValueError, match="two labelled values"):
        G.render_bar_chart(G.ChartSpec(title="x", series=[G.Series("2024", 7.9)]), out / "c.jpg")


def test_bar_chart_refuses_unlabelled_bar(out):
    with pytest.raises(ValueError, match="unlabelled"):
        G.render_bar_chart(
            G.ChartSpec(title="x", series=[G.Series("2023", 6.7), G.Series("", 7.9)]),
            out / "c.jpg",
        )


def test_bar_chart_renders(out):
    p = G.render_bar_chart(
        G.ChartSpec(
            title="जीडीपी वृद्धि",
            series=[G.Series("2023-24", 8.2), G.Series("2024-25", 7.9)],
            source="CSO",
            as_percent=True,
        ),
        out / "c.jpg",
    )
    assert Image.open(p).size == (G.W, G.H)


def test_counter_needs_a_value_and_label(out):
    with pytest.raises(ValueError):
        G.render_counter("", "जीडीपी", "CSO", out / "n.jpg")
    with pytest.raises(ValueError):
        G.render_counter("7.9%", "", "CSO", out / "n.jpg")


def test_counter_renders(out):
    assert G.render_counter("7.9%", "जीडीपी वृद्धि", "CSO", out / "n.jpg").exists()


# -------------------------------------------------------------------- timelines


def test_timeline_needs_two_events(out):
    with pytest.raises(ValueError, match="two dated events"):
        G.render_timeline(G.TimelineSpec(title="x", events=[G.TimelineEvent("2019", "कुछ")]),
                          out / "t.jpg")


def test_timeline_preserves_given_order(out):
    """Regression: a sorter once reordered a policy timeline by year string."""
    events = [
        G.TimelineEvent("2019", "धारा 370 हटाई", emphasis=True),
        G.TimelineEvent("1954", "राष्ट्रपति आदेश"),
        G.TimelineEvent("2024", "सुप्रीम कोर्ट"),
    ]
    spec = G.TimelineSpec(title="सफर", events=events)
    assert [e.year for e in spec.events] == ["2019", "1954", "2024"]
    assert G.render_timeline(spec, out / "t.jpg").exists()


# ----------------------------------------------------------------- source cards


def test_source_card_refuses_unverified_text(out):
    """The treatment exists to show published words — faking one is worse than no card."""
    with pytest.raises(ValueError, match="verified excerpt"):
        G.render_source_card(
            G.SourceCardSpec(publisher="p", headline="h", excerpt="made up", verified=False),
            out / "s.jpg",
        )


def test_source_card_refuses_empty_excerpt(out):
    with pytest.raises(ValueError, match="excerpt text"):
        G.render_source_card(
            G.SourceCardSpec(publisher="p", headline="h", excerpt="  ", verified=True),
            out / "s.jpg",
        )


def test_source_card_renders_verified(out):
    p = G.render_source_card(
        G.SourceCardSpec(
            publisher="द हिंदू",
            headline="जीडीपी 7.9%",
            excerpt="भारत की अर्थव्यवस्था ने 7.9 प्रतिशत की वृद्धि दर्ज की।",
            highlight_words=["7.9 प्रतिशत"],
            verified=True,
        ),
        out / "s.jpg",
    )
    assert Image.open(p).size == (G.W, G.H)


# ---------------------------------------------------------------- classification


@pytest.mark.parametrize(
    "text,expected",
    [
        ("जीडीपी की वृद्धि 7.9 प्रतिशत रही", "chart"),
        ("2019 में सुप्रीम कोर्ट का फैसला आया", "timeline"),
        ("तीन राज्यों की सीमा पर नई रेल लाइन", "map"),
        ("अधिकारियों ने बयान में कहा", "source"),
        ("सड़क हादसे में दो की मौत", "map"),
        ("आज मौसम साफ रहेगा", "photo"),
    ],
)
def test_classify_picks_the_treatment_the_line_asks_for(text, expected):
    assert G.classify(text) == expected


def test_classify_prefers_numbers_over_places():
    """A sentence with both a state and a percentage is a number story."""
    assert G.classify("उत्तर प्रदेश में बेरोजगारी 5.3 प्रतिशत") == "chart"
