"""Graph: find a node of the knowledge graph by name and see its direct neighbours drawn.
Clicking a node opens that node's neighbours; clicking an edge lists the pages that state it.

The search, the open node and the node it was opened from live in the URL
(/graph?q=teriyaki&id=26756&from=9465), so the browser's back button goes back along the
nodes opened, and Find goes back to the search's matches. Streamlit re-runs this script after
every click, so the last matches and the open node's neighbours are kept in
st.session_state: neither is asked for again until the search or the node changes.

The drawing is st-link-analysis (Cytoscape.js, a JavaScript graph library, as a Streamlit
widget): it gets the nodes and edges, and returns the last click.
"""
import math

import streamlit as st
from st_link_analysis import EdgeStyle, Event, NodeStyle, st_link_analysis

from ui.fmt import link
from ui.header import header
from ui.login import run_page
from ui.safe import md

EXAMPLE = "Teriyaki Sauce"
MAX_DRAWN = 40  # neighbours: about 95% of recipes have fewer; more labels than this overlap
HEIGHT = 700
COLORS = {"Recipe": "#c53948", "Ingredient": "#2e8b57", "Technique": "#8e5bb5",
          "Equipment": "#4a78b5", "Cuisine": "#c98a1b"}
GREY = "#8a8f98"
LAYOUT = {"name": "preset", "fit": True, "padding": 30}  # preset: we give the positions
CLICKS = [Event("node", "click", "node"), Event("edge", "click", "edge")]


class Style:
    """A Cytoscape style the component has no option for. The component only calls dump(), as
    on its NodeStyle and EdgeStyle."""

    def __init__(self, selector, **style):
        self.selector = selector
        self.style = {name.replace("_", "-"): value for name, value in style.items()}

    def dump(self):
        return {"selector": self.selector, "style": self.style}


# The component hides labels under 10 px on screen, which its own sizes are with more than
# about 20 nodes. Names go on a node's outer side (above, in the upper half), away from its
# line and arrowhead.
NODES = [Style("node", font_size=12, min_zoomed_font_size=5, text_wrap="wrap",
               text_max_width=130),
         Style("node[side='top']", text_valign="top", text_margin_y=-3)]
EDGES = [Style("edge", font_size=8, min_zoomed_font_size=5, arrow_scale=1.8)]
RING = {"outline_width": 1.5, "outline_color": "#1c83e1", "outline_offset": 3}

# The component has no option for the wheel's zoom speed either, and its default is about 5%
# a notch. Its frame is served by Streamlit itself, so a script on the page may set it. Each
# node opened is a new drawing, but Streamlit runs an unchanged script only once: so one timer,
# started once per browser tab, keeps setting it on whatever drawing is shown.
FAST_ZOOM = """<script>
window.fastZoom ??= setInterval(() => {
  for (const frame of document.querySelectorAll('iframe[title*="st_link_analysis"]')) {
    const cy = frame.contentDocument?.getElementById('cy')?._cyreg?.cy;
    if (cy) cy.renderer().wheelSensitivity = 4;
  }
}, 300);</script>"""


def show(api, role):
    header("Graph", back=("Back to the dashboard", "dashboard.py", None))
    params, state = st.query_params, st.session_state
    q = params.get("q", "")
    node_id, came_from = (int(params[key]) if params.get(key, "").isdigit() else None
                          for key in ("id", "from"))
    shown = neighbors(api, node_id) if node_id is not None else None
    # As on the Search page: the box is filled from the URL only when it changes. It keeps the
    # search while nodes are opened; a node opened without one (a shared link) shows its name.
    if state.get("graph_url") != (q, node_id) or "graph_name" not in state:
        state.graph_name = q or (shown["nodes"][0]["name"] if shown else EXAMPLE)
        state.graph_url = (q, node_id)
    with st.form("graph_form"):
        name_col, button_col = st.columns([6, 1], vertical_alignment="bottom")
        typed = name_col.text_input("Name", key="graph_name", help="Part of a recipe, "
                                    "ingredient, technique, equipment or cuisine name")
        submitted = button_col.form_submit_button("Find", type="primary", width="stretch")
    if submitted and typed.strip():
        q, node_id, shown = typed.strip(), None, None
        st.query_params.from_dict({"q": q})  # a new URL: a new entry in the browser's history
        state.graph_url = (q, node_id)
    if q and not shown:
        if state.get("graph_found", {}).get("q") != q:
            state.graph_found = {"q": q, "nodes": api.graph_nodes(q)}
        found = state.graph_found["nodes"]
        if len(found) == 1:  # nothing to choose: open it
            shown = neighbors(api, found[0]["id"])
    if shown:
        drawing(shown, q, came_from)
    elif q:
        matches(found, q)
    else:
        st.caption("The facts found in the scraped pages, as a graph: what a recipe uses, "
                   "what an ingredient is made from or can replace, and which pages link.")


def open_node(node_id, q, came_from=None):
    """Open a node, keeping the search. As a button's callback it runs before the page is
    drawn again."""
    st.query_params.from_dict({k: str(v) for k, v in (("q", q), ("id", node_id),
                                                     ("from", came_from)) if v})


def matches(found, q):
    if not found:
        st.info(f"No node has \"{md(q)}\" in its name.")
        return
    for n in found:
        button_col, about_col = st.columns([2, 3], vertical_alignment="center")
        button_col.button(md(n["name"]), key=f"match-{n['id']}", width="stretch",
                          on_click=open_node, args=(n["id"], q))
        where = f" on {md(n['site'])}" if n["site"] else ""
        about_col.caption(f"{n['type']}{where}, {n['edges']} edge{'s' * (n['edges'] != 1)}")


def neighbors(api, node_id):
    """The node and its neighbours from the API, or as kept since the last click."""
    state = st.session_state
    if state.get("graph_shown", {}).get("id") != node_id:
        state.graph_shown = {"id": node_id, **api.graph_neighbors(node_id, limit=MAX_DRAWN)}
    return state.graph_shown


def drawing(shown, q, came_from):
    """The open node's title, the drawing, with a ring around the node we came from, and the
    sources of the edge clicked last."""
    node_id = shown["id"]
    start, *near = shown["nodes"]
    names = {n["id"]: n["name"] for n in shown["nodes"]}
    lines = joined(shown["edges"])

    st.subheader(md(start["name"]))
    count = f"{shown['total']} neighbour{'s' * (shown['total'] != 1)}"
    if len(near) < shown["total"]:
        count = f"{len(near)} of {count} shown, those joined by a fact first"
    page = f" · {link(start['url'])}" if start["url"] else ""
    st.caption(f"{start['type']} · {count}{page}")
    if not near:
        return  # nothing to draw
    st.markdown(" ".join(f"<span style='color:{color}'>●</span> {type}&ensp;"
                         for type, color in COLORS.items()), unsafe_allow_html=True)

    click = st_link_analysis(
        elements(shown["nodes"], lines), layout=LAYOUT, height=HEIGHT, events=CLICKS,
        node_styles=[*NODES, Style(f"node[id='n{came_from}']", **RING),
                     *(NodeStyle(type, color, "name") for type, color in COLORS.items())],
        edge_styles=[*EDGES, *around_start(node_id, lines),
                     *(EdgeStyle(label, GREY, "label", labeled=None, directed=True)
                       for label in {label_of(edges) for edges in lines.values()})],
        key=f"graph-{node_id}")  # a key per node: a new drawing, with no click yet
    st.html(FAST_ZOOM, unsafe_allow_javascript=True)
    target = click["data"]["target_id"] if click else ""
    if click and click["action"] == "node" and target != f"n{node_id}":
        open_node(int(target[1:]), q, node_id)
        st.rerun()
    ends = {line_id(*ends): ends for ends in lines}.get(target)
    if ends is None:
        st.caption("Click an edge to see the pages that state it, or a node to open it.")
        return
    sources(names, ends, lines[ends])


def joined(edges):
    """{(from, to): its edges}: several edges from one node to another are drawn as one line."""
    lines = {}
    for e in edges:
        lines.setdefault((e["from"], e["to"]), []).append(e)
    return lines


def label_of(edges):
    """The types on a line, facts before links: "USES, REFERS_TO"."""
    return ", ".join(sorted({e["type"] for e in edges}, key=lambda t: (t == "REFERS_TO", t)))


def line_id(src, dst):
    return f"e{src}-{dst}"


def positions(n):
    """Where to draw n nodes: the open one in the middle, the others around it clockwise from
    the top, in the API's order (facts, then links). Every other one is nearer the middle, so
    names side by side don't overlap, and each line has its own angle: none runs behind
    another node, as with the automatic layouts."""
    around = [2 * math.pi * i / max(n - 1, 1) for i in range(n - 1)]
    near = 0.72 if n > 13 else 1  # few nodes: one ring has room for every name
    rings = [near if i % 2 else 1 for i in range(n - 1)]
    return [(0, 0)] + [(560 * r * math.sin(a), -310 * r * math.cos(a))
                       for a, r in zip(around, rings)]


def around_start(node_id, lines):
    """Lines stop short of the open node: past its name, and, with many lines coming in, far
    enough out that their arrowheads (9 units wide) fit side by side instead of merging."""
    incoming = sum(dst == node_id for _, dst in lines)
    gap = max(22, round(9 * incoming / (2 * math.pi)) - 10)
    return [Style(f"edge[target='n{node_id}']", target_distance_from_node=gap),
            Style(f"edge[source='n{node_id}']", source_distance_from_node=gap)]


def elements(nodes, lines):
    """The nodes and lines as the component wants them: "label" picks the style. Its side
    panel writes values into the page as HTML, and names come from scraped pages: without
    "<" and ">" they can't be tags."""
    def plain(name):
        return name.replace("<", "‹").replace(">", "›")
    return {"nodes": [{"data": {"id": f"n{n['id']}", "label": n["type"],
                                "name": plain(n["name"]),
                                "side": "top" if y < 0 else "bottom"}, "position": {"x": x, "y": y}}
                      for n, (x, y) in zip(nodes, positions(len(nodes)))],
            "edges": [{"data": {"id": line_id(src, dst), "label": label_of(edges),
                                "source": f"n{src}", "target": f"n{dst}"}}
                      for (src, dst), edges in lines.items()]}


def sources(names, ends, edges):
    """Each edge of the clicked line, with the pages that state it and their words."""
    src, dst = (md(names[end]) for end in ends)
    for e in edges:
        with st.container(border=True):
            amount = f" ({md(e['amount'])})" if e["amount"] else ""
            st.markdown(f"**{src}** {md(e['type'])} **{dst}**{amount}")
            for source in e["evidence"]:
                st.markdown(f"> {md(source['span'])}")
                st.caption(link(source["url"]))


if __name__ == "__main__":  # run as a page of ui/app.py
    run_page(show)
