#include "e1m1_reader.h"

static uint32_t le16(const uint8_t *at)
{
    return (uint32_t)at[0] | (uint32_t)at[1] << 8;
}

static uint32_t le32(const uint8_t *at)
{
    return le16(at) | le16(at + 2) << 16;
}

typedef uint32_t E1Word __attribute__((may_alias));

static void copy_bytes(uint8_t *out, const uint8_t *in, size_t count)
{
    /* With matching alignment an overlapping LZ back-reference may copy
       whole words safely: the matching alignment makes distance >= 4. */
    if (!(((uintptr_t)out ^ (uintptr_t)in) & 3)) {
        while (count && ((uintptr_t)out & 3)) {
            *out++ = *in++;
            --count;
        }
        while (count >= 4) {
            *(E1Word *)out = *(const E1Word *)in;
            out += 4;
            in += 4;
            count -= 4;
        }
    }
    while (count--)
        *out++ = *in++;
}

static int optical_read(E1Reader *reader, uint32_t lba, uint32_t sectors, void *out)
{
    reader->optical_reads++;
    reader->optical_sectors += sectors;
    return reader->read_sectors(reader->disc, reader->first_lba + lba, sectors, out) ?
        E1_IO_ERROR : E1_SUCCESS;
}

static int read_length(unsigned initial, const uint8_t **in, const uint8_t *end,
                       size_t *count)
{
    *count = initial;
    if (initial != 15)
        return 1;
    unsigned byte;
    do {
        if (*in == end)
            return 0;
        byte = *(*in)++;
        *count += byte;
    } while (byte == 255);
    return 1;
}

static int decode(const uint8_t *in, size_t in_count, uint8_t *out, size_t out_count)
{
    const uint8_t *end = in + in_count;
    const uint8_t *output_end = out + out_count;
    const uint8_t *output_begin = out;

    while (in != end) {
        const unsigned opcode = *in++;
        size_t literals;
        if (!read_length(opcode >> 4, &in, end, &literals) ||
            literals > (size_t)(end - in) || literals > (size_t)(output_end - out))
            return E1_BAD_PACK;
        copy_bytes(out, in, literals);
        out += literals;
        in += literals;
        if (in == end)
            break;

        if (end - in < 2)
            return E1_BAD_PACK;
        unsigned distance = le16(in);
        in += 2;

        size_t matches;
        if (!read_length(opcode & 15, &in, end, &matches))
            return E1_BAD_PACK;
        matches += 4;
        if (!distance || distance > (size_t)(out - output_begin) ||
            matches > (size_t)(output_end - out))
            return E1_BAD_PACK;
        const uint8_t *match = out - distance;
        copy_bytes(out, match, matches);
        out += matches;
    }
    return out == output_end ? E1_SUCCESS : E1_BAD_PACK;
}

int e1_open(E1Reader *reader, E1ReadSectors read_sectors, void *disc, uint32_t first_lba)
{
    reader->read_sectors = read_sectors;
    reader->disc = disc;
    reader->first_lba = first_lba;
    reader->virtual_bytes = reader->block_count = 0;
    reader->optical_reads = reader->optical_sectors = reader->hits = reader->misses = 0;
#if defined(PTS_WARM_BYTES) || defined(PTS_BAKED_BYTES)
    reader->warm = NULL;
#endif
#ifdef PTS_WARM_BYTES
    for (unsigned i = 0; i < E1_DIRECTORY_ENTRIES; ++i)
        reader->warm_sector[i] = UINT16_MAX;
#endif
#ifdef PTS_BAKED_BYTES
    for (unsigned i = 0; i < E1_DIRECTORY_ENTRIES; ++i)
        reader->baked_offset[i] = UINT32_MAX;
#endif

    for (unsigned i = 0; i < E1_CACHE_PAGES; ++i) {
        reader->order[i] = i;
        reader->tags[i] = UINT16_MAX;
    }

    if (!read_sectors)
        return E1_RANGE;
    int status = optical_read(reader, 0, 1, reader->staging);
    if (status)
        return status;
    const uint8_t *at = reader->staging;
    const uint32_t bytes = le32(at + 12);
    const uint32_t blocks = le32(at + 16);
    const uint32_t sectors = le32(at + 20);
    if (le32(at) != 0x4b503145u || le32(at + 4) != 1 || le32(at + 8) != E1_BLOCK_BYTES ||
        !bytes || !blocks || blocks > E1_DIRECTORY_ENTRIES ||
        (bytes - 1) / E1_BLOCK_BYTES + 1 != blocks ||
        sectors < 3 || sectors - 1 > UINT32_MAX - first_lba)
        return E1_BAD_PACK;
    status = optical_read(reader, 1, 1, reader->staging);
    if (status)
        return status;
    uint32_t expected_lba = 2;
    for (uint32_t i = 0; i < blocks; ++i) {
        const uint8_t *entry = reader->staging + i * 8;
        const uint32_t length = le16(entry + 6);
        const uint32_t raw = i + 1 < blocks ? E1_BLOCK_BYTES : bytes - i * E1_BLOCK_BYTES;
        const uint32_t count = le16(entry + 4);
        if (le32(entry) != expected_lba || !length || length > raw ||
            count != (length + E1_SECTOR_BYTES - 1) / E1_SECTOR_BYTES)
            return E1_BAD_PACK;
        reader->directory[i] = (E1Block){expected_lba, count, length};
        expected_lba += count;
    }
    if (expected_lba != sectors)
        return E1_BAD_PACK;
    reader->virtual_bytes = bytes;
    reader->block_count = blocks;
    return E1_SUCCESS;
}

#ifdef PTS_BAKED_BYTES
int e1_bind_baked(E1Reader *reader, const uint8_t *buffer, size_t size,
                  const uint8_t *pages, unsigned count)
{
    unsigned used = 0;
    for (unsigned i = 0; i < count; ++i) {
        const unsigned page = pages[i];
        if (page >= reader->block_count || (i && page <= pages[i-1]))
            return E1_RANGE;
        reader->baked_offset[page] = used;
#ifdef PTS_BAKED_RAW
        const unsigned size = page + 1 < reader->block_count ?
            E1_BLOCK_BYTES : reader->virtual_bytes - page * E1_BLOCK_BYTES;
#else
        const unsigned size = reader->directory[page].bytes;
#endif
        used += (size + 3u) & ~3u;
    }
    if (((size_t)used + E1_SECTOR_BYTES - 1) / E1_SECTOR_BYTES * E1_SECTOR_BYTES != size)
        return E1_BAD_PACK;
    reader->warm = buffer;
    return E1_SUCCESS;
}
#endif

#ifdef PTS_WARM_BYTES
int e1_warm(E1Reader *reader, uint8_t *buffer, size_t capacity,
            const uint8_t *pages, unsigned count)
{
    unsigned next = 0, used = 0;
    while (next < count) {
        const unsigned page = pages[next];
        if (page >= reader->block_count || (next && page <= pages[next-1]))
            return E1_RANGE;
        const unsigned first = reader->directory[page].lba;
        unsigned sectors = 0;
        do {
            const unsigned active = pages[next++];
            reader->warm_sector[active] = used + sectors;
            sectors += reader->directory[active].sectors;
        } while (next < count && pages[next] == pages[next-1]+1 &&
                 pages[next] < reader->block_count);
        if ((used + sectors) * E1_SECTOR_BYTES > capacity)
            return E1_RANGE;
        const int status = optical_read(reader, first, sectors, buffer + used * E1_SECTOR_BYTES);
        if (status)
            return status;
        used += sectors;
    }
    reader->warm = buffer;
    return E1_SUCCESS;
}
#endif

static int page_slot(E1Reader *reader, unsigned page, unsigned *result)
{
    unsigned rank = 0;
    while (rank < E1_CACHE_PAGES && reader->tags[reader->order[rank]] != page)
        ++rank;
    if (rank < E1_CACHE_PAGES) {
        reader->hits++;
    } else {
        reader->misses++;
        rank = E1_CACHE_PAGES - 1;
        const unsigned slot = reader->order[rank];
        const E1Block block = reader->directory[page];
        const unsigned raw = page + 1 < reader->block_count ?
            E1_BLOCK_BYTES : reader->virtual_bytes - page * E1_BLOCK_BYTES;
        const uint8_t *packed = reader->staging;
        int status;
#ifdef PTS_WARM_BYTES
        if (reader->warm && reader->warm_sector[page] != UINT16_MAX)
            packed = reader->warm + reader->warm_sector[page] * E1_SECTOR_BYTES;
        else
#endif
#if defined(PTS_BAKED_BYTES) && !defined(PTS_BAKED_RAW)
        if (reader->warm && reader->baked_offset[page] != UINT32_MAX)
            packed = reader->warm + reader->baked_offset[page];
        else
#endif
        {
            status = optical_read(reader, block.lba, block.sectors, reader->staging);
            if (status)
                return status;
        }
        reader->tags[slot] = UINT16_MAX;
        if (block.bytes == raw)
            copy_bytes(reader->cache[slot], packed, raw);
        else {
            #ifdef PTS_BAKED_SPRITES
            __asm__ volatile ("sll $0, $0, 29" ::: "memory");
            #endif
            status = decode(packed, block.bytes, reader->cache[slot], raw);
            #ifdef PTS_BAKED_SPRITES
            __asm__ volatile ("sll $0, $0, 30" ::: "memory");
            #endif
            if (status)
                return status;
        }
        reader->tags[slot] = page;
    }

    const unsigned slot = reader->order[rank];
    for (; rank; --rank)
        reader->order[rank] = reader->order[rank - 1];
    reader->order[0] = slot;
    *result = slot;
    return E1_SUCCESS;
}

int e1_read(E1Reader *reader, uint32_t offset, void *output, size_t count)
{
    if (!reader->block_count || offset > reader->virtual_bytes ||
        count > reader->virtual_bytes - offset || (count && !output))
        return E1_RANGE;

    uint8_t *out = output;
    while (count) {
        const unsigned page = offset / E1_BLOCK_BYTES;
        const unsigned within = offset % E1_BLOCK_BYTES;
        size_t chunk = E1_BLOCK_BYTES - within;
        if (count < chunk)
            chunk = count;
#ifdef PTS_BAKED_RAW
        if (reader->warm && reader->baked_offset[page] != UINT32_MAX)
            copy_bytes(out, reader->warm + reader->baked_offset[page] + within, chunk);
        else
#endif
        {
            unsigned slot;
            const int status = page_slot(reader, page, &slot);
            if (status)
                return status;
            copy_bytes(out, reader->cache[slot] + within, chunk);
        }
        count -= chunk;
        offset += chunk;
        out += chunk;
    }
    return E1_SUCCESS;
}

