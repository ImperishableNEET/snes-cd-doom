"""Reuse recent BSP leaves for identical coordinates in the current map."""


def cache_subsector_queries(src):
    main = src / "r_main.c"
    text = main.read_text(encoding="utf-8")
    signature = "subsector_t *R_PointInSubsector(fixed_t x, fixed_t y) {"
    if text.count(signature) != 1:
        raise ValueError("Cannot locate the subsector query")
    text = text.replace(signature, "static subsector_t *N32_FindSubsector(fixed_t x, fixed_t y) {")
    start = text.index("static subsector_t *N32_FindSubsector(")
    stop = text.index("\n}", start) + 2
    text = text[:stop] + """

enum { N32_SUBSECTOR_SLOTS = 512 };
static struct n32_subsector_entry {
    fixed_t x, y;
    subsector_t *leaf;
} n32_subsector_cache[N32_SUBSECTOR_SLOTS];

void N32_ClearSubsectorCache(void)
{
    memset(n32_subsector_cache, 0, sizeof(n32_subsector_cache));
}

subsector_t *R_PointInSubsector(fixed_t x, fixed_t y)
{
    unsigned ux = x, uy = y;
    unsigned slot = ((ux >> 19) ^ (ux >> 11) ^ (uy >> 14) ^ (uy >> 22)) &
                    (N32_SUBSECTOR_SLOTS - 1);
    struct n32_subsector_entry *entry = &n32_subsector_cache[slot];
    if (entry->leaf && entry->x == x && entry->y == y)
        return entry->leaf;
    subsector_t *leaf = N32_FindSubsector(x, y);
    entry->x = x;
    entry->y = y;
    entry->leaf = leaf;
    return leaf;
}
""" + text[stop:]
    main.write_text(text, encoding="utf-8")

    setup = src / "p_setup.c"
    text = setup.read_text(encoding="utf-8")
    marker = "  P_InitThinkers();"
    if text.count(marker) != 1:
        raise ValueError("Cannot locate Doom's level setup")
    # Neither moving sectors nor doors can alter the BSP partition. A new
    # level can reuse the same allocation addresses, so clear explicitly.
    text = text.replace(marker, "  extern void N32_ClearSubsectorCache(void);\n"
                        "  N32_ClearSubsectorCache();\n" + marker)
    setup.write_text(text, encoding="utf-8")
