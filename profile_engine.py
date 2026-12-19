"""Insert side-effect-free cycle attribution markers in the Doom engine."""

CATEGORIES = {
    "display": 20,
    "bsp": 21,
    "wallColumns": 22,
    "planes": 23,
    "sky": 24,
    "maskedAndSprites": 25,
    "simulation": 26,
    "flatSpans": 27,
    "columnPixels": 28,
}
END = 31


def marker(index):
    return f'__asm__ volatile ("sll $0, $0, {index}" ::: "memory");'


def surround(statement, group):
    return f"{marker(CATEGORIES[group])}\n  {statement}\n  {marker(END)}"


def instrument(source):
    edits = {
        "r_main.c": (
            ("R_RenderBSPNode(numnodes - 1);", "bsp"),
            ("R_DrawPlanes();", "planes"),
            ("R_DrawMasked();", "maskedAndSprites"),
        ),
        "r_segs.c": (("R_RenderSegLoop();", "wallColumns"),),
        "r_plane.c": (("spanfunc();", "flatSpans"),),
        "d_main.c": (
            ("TryRunTics();", "simulation"),
        ),
    }
    for name, groups in edits.items():
        path = source / name
        text = path.read_text(encoding="utf-8")
        for statement, group in groups:
            if text.count(statement) != 1:
                raise ValueError(f"Expected exactly one profiler site {name}: {statement!r}")
            text = text.replace(statement, surround(statement, group))
        path.write_text(text, encoding="utf-8")

    # Fixed-clock builds call D_Display and G_Ticker directly from the
    # platform. Wrap their definitions so that both entry points are visible.
    for filename, function, group in (
        ("d_main.c", "D_Display", "display"),
        ("g_game.c", "G_Ticker", "simulation"),
    ):
        path = source / filename
        text = path.read_text(encoding="utf-8")
        signature = f"void {function}(void) {{"
        if text.count(signature) != 1:
            raise ValueError(f"Could not wrap {function}")
        wrapped = f"pts_profile_{function}"
        replacement = (
            f"static void {wrapped}(void);\n"
            f"{signature}\n"
            f"  {marker(CATEGORIES[group])}\n"
            f"  {wrapped}();\n"
            f"  {marker(END)}\n"
            f"}}\n"
            f"static void {wrapped}(void) {{"
        )
        path.write_text(text.replace(signature, replacement), encoding="utf-8")

    path = source / "r_draw.c"
    text = path.read_text(encoding="utf-8")
    column = text.index("void R_DrawColumn(void) {")
    column_end = text.index("\n}", column)
    queue = text.find("  PTS_QueueIndexed(", column, column_end)
    if queue >= 0:
        begin = queue
        end = text.index("});", begin, column_end) + len("});")
    else:
        begin = text.index("  do {", column, column_end)
        end = text.index("  } while (count--);", begin, column_end) + len("  } while (count--);")
    text = text[:begin] + "  " + surround(text[begin:end], "columnPixels") + text[end:]
    path.write_text(text, encoding="utf-8")

    path = source / "r_plane.c"
    text = path.read_text(encoding="utf-8")
    sky = "if (pl->picnum == skyflatnum) {"
    if text.count(sky) != 1:
        raise ValueError("Could not locate the sky draw loop for profiling")
    start = text.index(sky) + len(sky)
    end = text.index("      continue;", start)
    text = (text[:start] + "\n      " + marker(CATEGORIES["sky"]) + text[start:end] +
            marker(END) + "\n" + text[end:])
    path.write_text(text, encoding="utf-8")
