#ifndef PTS_E1M1_READER_H
#define PTS_E1M1_READER_H

#include <stddef.h>
#include <stdint.h>

#ifndef E1_CACHE_PAGES
#define E1_CACHE_PAGES 4
#endif

enum {
    E1_SECTOR_BYTES = 2048,
    E1_BLOCK_BYTES = 32768,
    E1_DIRECTORY_ENTRIES = E1_SECTOR_BYTES / 8
};

/* This callback may wait for or yield to the optical device. Return 0 on success. */
typedef int (*E1ReadSectors)(void *disc, uint32_t lba, uint32_t count, void *output);

typedef struct {
    uint32_t lba;
    uint16_t sectors;
    uint16_t bytes;
} E1Block;

typedef struct {
    E1ReadSectors read_sectors;
    void *disc;
    uint32_t first_lba, virtual_bytes, block_count;
    uint32_t optical_reads, optical_sectors, hits, misses;
    E1Block directory[E1_DIRECTORY_ENTRIES];
#if defined(PTS_WARM_BYTES) || defined(PTS_BAKED_BYTES)
    const uint8_t *warm;
#endif
#ifdef PTS_WARM_BYTES
    uint16_t warm_sector[E1_DIRECTORY_ENTRIES];
#endif
#ifdef PTS_BAKED_BYTES
    uint32_t baked_offset[E1_DIRECTORY_ENTRIES];
#endif
    uint16_t tags[E1_CACHE_PAGES];
    uint8_t order[E1_CACHE_PAGES]; /* Most to least recently used. */
    _Alignas(4) uint8_t staging[E1_BLOCK_BYTES];
    _Alignas(4) uint8_t cache[E1_CACHE_PAGES][E1_BLOCK_BYTES];
} E1Reader;

enum {
    E1_SUCCESS = 0,
    E1_IO_ERROR = -1,
    E1_BAD_PACK = -2,
    E1_RANGE = -3
};

/* Returns E1_BAD_PACK on invalid headers or directories and E1_IO_ERROR on read failure. */
int e1_open(E1Reader *reader, E1ReadSectors read_sectors, void *disc, uint32_t first_lba);
#ifdef PTS_WARM_BYTES
int e1_warm(E1Reader *reader, uint8_t *buffer, size_t capacity,
            const uint8_t *pages, unsigned count);
#endif
#ifdef PTS_BAKED_BYTES
int e1_bind_baked(E1Reader *reader, const uint8_t *buffer, size_t size,
                  const uint8_t *pages, unsigned count);
#endif

/* All bytes are copied into caller-owned memory. No cache pointer escapes. */
int e1_read(E1Reader *reader, uint32_t offset, void *out, size_t count);

#endif

