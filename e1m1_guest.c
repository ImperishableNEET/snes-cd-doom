/* Hardware smoke test for a bounded E1M1 read path, without the Doom engine. */
#include "pts_cd.h"
#include "e1m1_reader.c"

enum { PACK_LBA = 64, RESULT_REGISTER = 0xb4 / 4, STATUS_ADDRESS = 0x700 };
static E1Reader reader;
static uint8_t wad_chunk[512];

typedef struct {
    uint32_t state, error, started, completed;
    uint32_t map_hash, palette_hash, map_bytes;
    uint32_t reads, sectors, hits, misses, warm_reads, reader_bytes, virtual_bytes;
    uint32_t palette_offset, palette_bytes;
} Bench;

static volatile Bench *const report = (volatile Bench *)(0x80000000u + STATUS_ADDRESS);

static int read_sectors(void *disc, uint32_t lba, uint32_t count, void *out)
{
    (void)disc;
    const uint32_t args[] = {lba, count, (uint32_t)(uintptr_t)out & 0x1fffffffu};
    pts_submit(PTS_READ_SECTORS, args, 3);
    while (PTS_MMIO[PTS_CD_BUSY])
        pts_wait_frame();
    return PTS_MMIO[RESULT_REGISTER] == 1 ? 0 : -1;
}

static int fold(uint32_t offset, uint32_t count, uint32_t *hash)
{
    while (count) {
        unsigned part = count < sizeof(wad_chunk) ? count : sizeof(wad_chunk);
        int status = e1_read(&reader, offset, wad_chunk, part);
        if (status)
            return status;
        for (unsigned i = 0; i < part; ++i)
            *hash = (*hash ^ wad_chunk[i]) * 16777619u;
        offset += part;
        count -= part;
    }
    return E1_SUCCESS;
}

static void finish(int status)
{
    report->error = status;
    report->reads = reader.optical_reads;
    report->sectors = reader.optical_sectors;
    report->hits = reader.hits;
    report->misses = reader.misses;
    report->reader_bytes = sizeof(reader);
    report->virtual_bytes = reader.virtual_bytes;
    report->completed = PTS_MMIO[PTS_FRAME];
    report->state = status ? 255 : 2;
}

void pts_main(void)
{
    report->state = 1;
    report->started = PTS_MMIO[PTS_FRAME];
    int status = e1_open(&reader, read_sectors, NULL, PACK_LBA);
    if (status) {
        finish(status);
        return;
    }
    uint8_t header[12];
    status = e1_read(&reader, 0, header, sizeof(header));
    if (status || le32(header) != 0x44415749u) {
        finish(status ? status : E1_BAD_PACK);
        return;
    }
    uint32_t count = le32(header + 4), directory = le32(header + 8);
    if (directory > reader.virtual_bytes || count > (reader.virtual_bytes-directory)/16) {
        finish(E1_BAD_PACK);
        return;
    }
    uint32_t map_hash = 2166136261u, map_bytes = 0, palette = 0, palette_bytes = 0;
    uint32_t map_index = 0;
    uint8_t entry[16];
    for (uint32_t i = 0; i < count; ++i) {
        status = e1_read(&reader, directory + i * 16, entry, sizeof(entry));
        if (status) {
            finish(status);
            return;
        }
        if (le32(entry + 8) == 0x314d3145u && le32(entry + 12) == 0)
            map_index = i + 1;
        if (le32(entry + 8) == 0x59414c50u && le32(entry + 12) == 0x004c4150u) {
            palette = le32(entry);
            palette_bytes = le32(entry + 4);
        }
    }
    if (!map_index || count - map_index < 10 || !palette_bytes) {
        finish(E1_BAD_PACK);
        return;
    }
    for (unsigned i = 0; i < 10; ++i) {
        status = e1_read(&reader, directory + (map_index + i) * 16, entry, sizeof(entry));
        if (!status)
            status = fold(le32(entry), le32(entry + 4), &map_hash);
        if (status) {
            finish(status);
            return;
        }
        map_bytes += le32(entry + 4);
    }
    uint32_t palette_hash = 2166136261u;
    status = fold(palette, palette_bytes, &palette_hash);
    if (status) {
        finish(status);
        return;
    }
    const uint32_t before_warm = reader.optical_reads;
    uint32_t warm_hash = 2166136261u;
    status = fold(palette, palette_bytes, &warm_hash);
    if (!status && warm_hash != palette_hash)
        status = E1_BAD_PACK;
    report->warm_reads = reader.optical_reads - before_warm;
    report->map_hash = map_hash;
    report->map_bytes = map_bytes;
    report->palette_hash = palette_hash;
    report->palette_offset = palette;
    report->palette_bytes = palette_bytes;
    finish(status);
}

