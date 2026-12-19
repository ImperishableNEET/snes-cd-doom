"""Build a sector-indexed virtual IWAD for one vanilla Doom map."""
import argparse
from collections import OrderedDict
from pathlib import Path
import re
import struct
import tarfile

from level import name8

SECTOR = 2048
PAGE = 32768
HEADER = struct.Struct('<4s5I')
ENTRY = struct.Struct('<IHH')
MAP_LUMPS = 'THINGS LINEDEFS SIDEDEFS VERTEXES SEGS SSECTORS NODES SECTORS REJECT BLOCKMAP'.split()


def from_name8(value):
    return value.split(b'\0', 1)[0].decode('ascii').upper()


def animation_ranges(archive):
    if archive:
        with tarfile.open(archive, 'r:gz') as tar:
            member = next(name for name in tar.getnames() if name.endswith('/src/p_spec.c'))
            text = tar.extractfile(member).read().decode()
        ranges = [(int(kind in ('true', '1')), first, last)
                  for kind, last, first in re.findall(
                      r'\{\s*(false|true|[01])\s*,\s*"([A-Z0-9_]+)"\s*,\s*"([A-Z0-9_]+)"\s*,\s*\d+\s*\}', text)]
        if not ranges:
            raise ValueError('could not read animation definitions from the Doom engine')
        return ranges
    # Include the complete stock animation list even with no engine archive on hand.
    return [(0, first, last) for first, last in (
        ('NUKAGE1','NUKAGE3'),('FWATER1','FWATER4'),('SWATER1','SWATER4'),
        ('LAVA1','LAVA4'),('BLOOD1','BLOOD3'),('RROCK05','RROCK08'),
        ('SLIME01','SLIME04'),('SLIME05','SLIME08'),('SLIME09','SLIME12'))] + [
        (1, first, last) for first, last in (
        ('BLODGR1','BLODGR4'),('SLADRIP1','SLADRIP3'),('BLODRIP1','BLODRIP4'),
        ('FIREWALA','FIREWALL'),('GSTFONT1','GSTFONT3'),('FIRELAV3','FIRELAVA'),
        ('FIREMAG1','FIREMAG3'),('FIREBLU1','FIREBLU2'),('ROCKRED1','ROCKRED3'),
        ('BFALL1','BFALL4'),('SFALL1','SFALL4'),('WFALL1','WFALL4'),('DBRAIN1','DBRAIN4'))]


def encode_wad(records):
    data = bytearray(b'IWAD' + bytes(8))
    directory = bytearray()
    for name, raw in records:
        data.extend(bytes((-len(data)) % 4))
        directory.extend(struct.pack('<II8s', len(data), len(raw), name8(name)))
        data.extend(raw)
    struct.pack_into('<II', data, 4, len(records), len(data))
    return bytes(data + directory)


def wad_records(data, magic):
    if len(data) < 12 or data[:4] != magic:
        raise ValueError(f'expected a {magic.decode()} file')
    count, directory = struct.unpack_from('<II', data, 4)
    if directory < 12 or directory + count*16 > len(data):
        raise ValueError('WAD directory is outside the file')
    records = []
    for offset, size, name in struct.iter_unpack('<II8s', data[directory:directory + count*16]):
        if size and (offset < 12 or offset + size > len(data)):
            raise ValueError('WAD lump is outside the file')
        records.append((from_name8(name), data[offset:offset+size]))
    return records


def select_map(records, map_name):
    index = next((i for i in range(len(records)-1, -1, -1)
                  if records[i][0] == map_name), None)
    if index is None:
        raise ValueError(f'{map_name} is absent from the selected WAD')
    level = records[index:index+11]
    if ([key for key, _ in level] != [map_name, *MAP_LUMPS]
            or any(name == 'BEHAVIOR' for name, _ in records[index+11:index+12])):
        raise ValueError(f'expected a standard Doom-format {map_name} map')
    sizes = dict(zip(MAP_LUMPS, (10, 14, 30, 4, 12, 4, 28, 26, 1, 2)))
    if (any(len(raw) % sizes[name] for name, raw in level[1:])
            or level[7][1].startswith((b'XNOD', b'ZNOD', b'xNd4'))):
        raise ValueError(f'{map_name} needs vanilla map records and BSP nodes')
    return level


_SKY_METADATA = (
    ('UMAPINFO', b'skytexture'),
    ('ZMAPINFO', b'sky1'),
    ('MAPINFO', b'sky1'),
    ('DMAPINFO', b'sky1'),
)
_MAPINFO_TOKEN = re.compile(rb'//[^\r\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|[A-Za-z0-9_]+|[{}=,]', re.S)


def _sky_override(raw, map_name, property_name):
    tokens = [token for token in _MAPINFO_TOKEN.findall(raw)
              if not token.startswith((b'//', b'/*'))]
    depth = 0
    active = False
    result = None
    for i, token in enumerate(tokens):
        if not depth and token.lower() == b'map' and i + 1 < len(tokens):
            name = tokens[i + 1].strip(b'"').upper()
            active = name == map_name and b'{' in tokens[i + 2:i + 4]
        elif token == b'{':
            depth += 1
        elif token == b'}':
            depth = max(0, depth - 1)
            if not depth:
                active = False
        elif active and depth == 1 and token.lower() == property_name:
            values = tokens[i + 1:i + 3]
            if values and values[0] == b'=':
                values = values[1:]
            if values and re.fullmatch(rb'[A-Za-z0-9_]{1,8}', values[0].strip(b'"')):
                result = values[0].strip(b'"').decode('ascii').upper()
    return result


def level_sky(map_name, *wad_resources):
    for resources in wad_resources:
        for lump, property_name in _SKY_METADATA:
            if lump in resources:
                sky = _sky_override(resources[lump], map_name.encode('ascii'), property_name)
                if sky:
                    return sky
    if map_name.startswith('MAP'):
        number = int(map_name[3:])
        return 'SKY1' if number < 12 else 'SKY2' if number < 21 else 'SKY3'
    return 'SKY' + map_name[1]


def dehacked_null_actions(pwad):
    """Accept title metadata and explicit BEX action removals."""
    data = dict(wad_records(pwad, b'PWAD')).get('DEHACKED', b'')
    section = b''
    frames = []
    for raw in data.splitlines():
        line = raw.strip()
        if not line or line.startswith(b'#'):
            continue
        if line.startswith(b'['):
            section = line.upper()
            if section not in (b'[STRINGS]', b'[PARS]', b'[CODEPTR]'):
                raise ValueError(f'unsupported DeHackEd section {section!r}')
        elif section == b'[CODEPTR]':
            entry = re.fullmatch(rb'FRAME\s+(\d+)\s*=\s*NULL', line, re.I)
            if not entry or int(entry[1]) >= 967:
                raise ValueError('only DeHackEd action removals are supported')
            frames.append(int(entry[1]))
        elif section not in (b'[STRINGS]', b'[PARS]') and not re.fullmatch(
            rb'(?:Patch File for DeHackEd .*|(?:Doom version|Patch format)\s*=\s*\d+)', line, re.I
        ):
            raise ValueError('PWAD requires unsupported DeHackEd gameplay changes')
    return frames


def compact_iwad(wad, engine=None, *, map_name='E1M1', pwad=None, sprite_headers=False,
                 sky=None):
    map_name = map_name.upper()
    commercial = re.fullmatch(r'MAP(?:0[1-9]|[12][0-9]|3[0-2])', map_name)
    if not commercial and not re.fullmatch(r'E[1-4]M[1-9]', map_name):
        raise ValueError('expected a vanilla map name such as E1M1 or MAP01')
    ordered = wad_records(wad, b'IWAD')
    base = dict(ordered)
    if (('MAP01' if commercial else 'E1M1') not in base):
        raise ValueError(f'the IWAD does not use the map naming for {map_name}')
    overlay = wad_records(pwad, b'PWAD') if pwad is not None else []
    additions = dict(overlay)
    if overlay:
        if any(name in additions for name in ('S_START', 'SS_START', 'ANIMATED', 'SWITCHES', 'DECORATE', 'ZSCRIPT')):
            raise ValueError('PWAD changes sprites or engine definitions beyond the vanilla optical pack')
        dehacked_null_actions(pwad)
    source = {**base, **additions}
    level = select_map(overlay if pwad is not None else ordered, map_name)
    data = dict(level)
    walls = {from_name8(value)
             for record in struct.iter_unpack('<hh8s8s8sH', data['SIDEDEFS'])
             for value in record[2:5]} - {'-'}
    floors = {from_name8(value)
              for record in struct.iter_unpack('<hh8s8shhh', data['SECTORS'])
              for value in record[2:4]}
    walls.add(sky or level_sky(map_name, additions, base))
    floors.add('F_SKY1')

    textures = {}
    for name in ('TEXTURE1', 'TEXTURE2'):
        raw = source.get(name)
        if not raw:
            continue
        count, = struct.unpack_from('<I', raw)
        for offset in struct.unpack_from(f'<{count}I', raw, 4):
            patches, = struct.unpack_from('<H', raw, offset+20)
            textures[from_name8(raw[offset:offset+8])] = raw[offset:offset+22+10*patches]
    # Commercial Doom can resolve SKY3 at startup before assigning its level sky.
    walls.update(name for name in ('SKY1', 'SKY2', 'SKY3', 'SKY4') if name in textures)
    for wall in list(walls):
        if wall.startswith(('SW1', 'SW2')):
            pair = ('SW2' if wall[2] == '1' else 'SW1') + wall[3:]
            if pair in textures:
                walls.add(pair)

    keys = list(base)
    flat_order = [name for name in keys[keys.index('F_START')+1:keys.index('F_END')]
                  if len(base[name]) == 4096]
    in_flats = False
    for name, raw in overlay:
        if name in ('F_START', 'FF_START'):
            in_flats = True
        elif name in ('F_END', 'FF_END'):
            in_flats = False
        elif in_flats and len(raw) == 4096 and name not in flat_order:
            flat_order.append(name)
    border_flat = 'GRNROCK' if commercial else 'FLOOR7_2'
    if border_flat in flat_order:
        floors.add(border_flat)
    texture_order = list(textures)
    for kind, first, last in animation_ranges(engine):
        order = texture_order if kind else flat_order
        selected = walls if kind else floors
        if first in order and last in order:
            interval = order[order.index(first):order.index(last)+1]
            if selected.intersection(interval):
                selected.update(interval)

    if walls.difference(textures) or floors.difference(flat_order):
        raise ValueError(f'missing textures/flats: {walls.difference(textures)}, {floors.difference(flat_order)}')
    old_patch_table = source['PNAMES']
    patch_names = [from_name8(old_patch_table[i:i+8]) for i in range(4,len(old_patch_table),8)]
    patch_ids = {}
    definitions = []
    for key, original in textures.items():
        if key not in walls:
            continue
        definition = bytearray(original)
        patch_count, = struct.unpack_from('<H', definition, 20)
        for index in range(patch_count):
            slot = 26 + 10*index
            old_id, = struct.unpack_from('<H', definition, slot)
            patch = patch_names[old_id]
            patch_id = patch_ids.setdefault(patch, len(patch_ids))
            struct.pack_into('<H', definition, slot, patch_id)
        definitions.append(definition)
    reserved = bytearray(definitions[0])
    reserved[:8] = name8('NULLTEX')
    definitions.insert(0, reserved)
    offsets = []
    cursor = 4 + 4*len(definitions)
    for definition in definitions:
        offsets.append(cursor)
        cursor += len(definition)
    texture_data = struct.pack(f'<{len(offsets)+1}I',len(offsets),*offsets)+b''.join(definitions)
    pname_data = struct.pack('<I',len(patch_ids))+b''.join(name8(name) for name in patch_ids)

    palettes = [(name, source[name]) for name in ('PLAYPAL', 'COLORMAP')]
    metadata = palettes + [('PNAMES',pname_data),('TEXTURE1',texture_data)]
    patches = [(name,source[name]) for name in patch_ids]
    flat_section = [('F_START',b'')] + [(name,source[name]) for name in flat_order if name in floors] + [('F_END',b'')]
    # Preserve all stock sprite frames. This keeps pickups, projectiles, player
    # and death animations valid without observing or trimming a replay.
    sprites = [(name, source[name]) for name in keys[keys.index('S_START'):keys.index('S_END')+1]]
    if sprite_headers:
        metadata.append(('SPRHEAD',b''.join(raw[:8] for _,raw in sprites[1:-1])))
    ui = [(name, raw) for name, raw in source.items()
          if (len(name)==7 and name.startswith('AMMNUM') and name[-1] in '0123456789')
          or name.startswith(('STCFN','STTNUM','STYSNUM','STKEYS','STGNUM','STF','M_','WI'))
          or name.startswith('CWILV')
          or name in {'STBAR','STTPRCNT','STTMINUS','STARMS','WIMAP0','TITLEPIC','CREDIT','HELP','HELP1','HELP2','INTERPIC','BRDR_T','BRDR_B','BRDR_L','BRDR_R','BRDR_TL','BRDR_TR','BRDR_BL','BRDR_BR'}]
    sound = [(name, raw) for name, raw in source.items()
             if name.startswith('DS') or name in {f'D_{map_name}', 'D_INTER', 'D_INTRO', 'D_VICTOR'}]
    sections = {'metadata':metadata, 'map':level, 'patches':patches, 'flats':flat_section,
                'sprites':sprites, 'ui':ui, 'sound':sound}
    records = [record for section in sections.values() for record in section]
    return encode_wad(records), {name:sum(len(data) for _name,data in section) for name,section in sections.items()}


def encode_page(data):
    """LZ4-style opcodes with each block independent and matches 4+ bytes."""
    if not data:
        return b''
    out = bytearray()
    seen = {}
    cursor = anchor = 0

    def extended_length(base):
        while base >= 255:
            out.append(255)
            base -= 255
        out.append(base)

    while cursor+4 <= len(data):
        key = data[cursor:cursor+4]
        match = seen.get(key)
        seen[key] = cursor
        if match is None:
            cursor += 1
            continue
        size = 4
        while cursor+size < len(data) and data[match+size] == data[cursor+size]:
            size += 1
        literal = cursor-anchor
        out.append((min(15,literal)<<4) | min(15,size-4))
        if literal >= 15:
            extended_length(literal-15)
        out.extend(data[anchor:cursor])
        out.extend(struct.pack('<H',cursor-match))
        if size >= 19:
            extended_length(size-19)
        end = cursor+size
        for position in range(cursor+1,min(end,len(data)-3)):
            seen[data[position:position+4]] = position
        cursor = anchor = end
    if anchor < len(data):
        literal = len(data)-anchor
        out.append(min(15,literal)<<4)
        if literal >= 15:
            extended_length(literal-15)
        out.extend(data[anchor:])
    return bytes(out)


def decode_page(data, size):
    cursor = 0
    output = bytearray()

    def length(base):
        nonlocal cursor
        if base != 15:
            return base
        while cursor < len(data):
            step = data[cursor]
            cursor += 1
            base += step
            if step != 255:
                return base
        raise ValueError('truncated length')

    while cursor < len(data):
        token = data[cursor]
        cursor += 1
        literal = length(token>>4)
        if cursor+literal > len(data) or len(output)+literal > size:
            raise ValueError('literal outside block')
        output.extend(data[cursor:cursor+literal])
        cursor += literal
        if cursor == len(data):
            break
        if cursor+2 > len(data):
            raise ValueError('truncated offset')
        distance, = struct.unpack_from('<H',data,cursor)
        cursor += 2
        count = length(token&15)+4
        if distance == 0 or distance > len(output) or len(output)+count > size:
            raise ValueError('match outside block')
        for _ in range(count):
            output.append(output[-distance])
    if len(output) != size:
        raise ValueError('wrong output size')
    return bytes(output)


def make_pack(wad):
    blocks = [wad[i:i+PAGE] for i in range(0,len(wad),PAGE)]
    if not blocks or len(blocks)*ENTRY.size > SECTOR:
        raise ValueError('the guest supports 1 to 256 virtual pages')
    table_sectors = 1
    next_lba = 1+table_sectors
    directory = bytearray()
    payload = bytearray()
    for raw in blocks:
        compressed = encode_page(raw)
        data = compressed if len(compressed)<len(raw) else raw
        sectors = (len(data)+SECTOR-1)//SECTOR
        directory.extend(ENTRY.pack(next_lba,sectors,len(data)))
        payload.extend(data.ljust(sectors*SECTOR,b'\0'))
        next_lba += sectors
    fields = HEADER.pack(b'E1PK',1,PAGE,len(wad),len(blocks),next_lba)
    return fields.ljust(SECTOR,b'\0') + directory.ljust(table_sectors*SECTOR,b'\0') + payload


def place_resident_lumps(wad, reads, *, gameplay_only=False):
    """Group resident, boot and remaining payloads without changing WAD indices."""
    count, directory_offset = struct.unpack_from('<II',wad,4)
    directory = list(struct.iter_unpack('<II8s',wad[directory_offset:directory_offset+16*count]))
    read_extents=[(entry['offset'],entry['offset']+entry['size'],entry['gameplay']) for entry in reads]
    hot, boot, cold = [], [], []
    for index,(offset,size,_) in enumerate(directory):
        uses=[(order,play) for order,(start,end,play) in enumerate(read_extents)
              if size and offset<directory_offset and offset<end and offset+size>start]
        if uses:
            (hot if not gameplay_only or any(play for _,play in uses) else boot).append((uses[0][0],index))
        else:
            cold.append((index,index))
    if not hot:
        raise ValueError('No accessed WAD lumps in baked probe')
    data=bytearray(wad[:4]+struct.pack('<II',count,12)+bytes(16*count))
    offsets={}
    for group in (hot,boot,cold):
        for _,index in sorted(group):
            offset,size,name=directory[index]
            payload=wad[offset:offset+size]
            if payload not in offsets:
                data.extend(bytes((-len(data))%4))
                offsets[payload]=len(data)
                data.extend(payload)
            struct.pack_into('<II8s',data,12+16*index,offsets[payload],size,name)
        if group is hot:
            resident_pages=(len(data)+PAGE-1)//PAGE
            data.extend(bytes(resident_pages*PAGE-len(data)))
    return bytes(data),resident_pages


class CachedWad:
    """Virtual reads with a fixed-size LRU. The caller owns copied bytes."""

    def __init__(self, read_sectors, pages=4):
        if pages < 1:
            raise ValueError('at least one cache page required')
        self.read_sectors = read_sectors
        self.limit = pages
        self.reads = self.sectors = self.hits = self.misses = 0
        magic, version, page_bytes, self.size, count, total_sectors = HEADER.unpack_from(self._disc(0,1))
        if ((magic,version,page_bytes)!=(b'E1PK',1,PAGE) or not self.size
                or count*ENTRY.size > SECTOR or count!=(self.size+PAGE-1)//PAGE):
            raise ValueError('invalid pack header')
        table_sectors=(count*ENTRY.size+SECTOR-1)//SECTOR
        raw=self._disc(1,table_sectors)[:count*ENTRY.size]
        entries=list(ENTRY.iter_unpack(raw))
        last=1+table_sectors
        for i,(lba,sectors,size) in enumerate(entries):
            if lba!=last or not size or size>min(PAGE,self.size-i*PAGE) or sectors!=(size+SECTOR-1)//SECTOR:
                raise ValueError('invalid block location or size')
            last+=sectors
        if last!=total_sectors:
            raise ValueError('wrong pack sector count')
        self.entries=entries
        self.cache=OrderedDict()

    def _disc(self, lba, sectors):
        data=self.read_sectors(lba,sectors)
        self.reads+=1
        self.sectors+=sectors
        if len(data)!=sectors*SECTOR:
            raise ValueError('short optical read')
        return data

    def read(self, offset, size):
        if offset < 0 or size < 0 or offset+size > self.size:
            raise ValueError('read outside virtual WAD')
        result=bytearray()
        while size:
            index,within=divmod(offset,PAGE)
            if index in self.cache:
                self.hits+=1
                self.cache.move_to_end(index)
            else:
                self.misses+=1
                # Evict before decode so the fixed guest buffers never overcommit.
                if len(self.cache)==self.limit:
                    self.cache.popitem(last=False)
                lba,sectors,packed=self.entries[index]
                data=self._disc(lba,sectors)[:packed]
                raw_size=min(PAGE,self.size-index*PAGE)
                self.cache[index]=data if packed==raw_size else decode_page(data,raw_size)
            page=self.cache[index]
            count=min(size,len(page)-within)
            result.extend(page[within:within+count])
            offset+=count
            size-=count
        return bytes(result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('iwad', type=Path)
    parser.add_argument('pack',type=Path)
    parser.add_argument('--engine',type=Path)
    parser.add_argument('--virtual-wad',type=Path)
    parser.add_argument('--map', dest='map_name', default='E1M1')
    parser.add_argument('--pwad', type=Path)
    args=parser.parse_args()
    virtual,sections=compact_iwad(args.iwad.read_bytes(), args.engine,
                                  map_name=args.map_name,
                                  pwad=args.pwad.read_bytes() if args.pwad else None)
    packed=make_pack(virtual)
    reader=CachedWad(lambda lba,count:packed[lba*SECTOR:(lba+count)*SECTOR])
    assert reader.read(0,len(virtual))==virtual
    args.pack.write_bytes(packed)
    if args.virtual_wad:
        args.virtual_wad.write_bytes(virtual)
    print(sections)
    print(f'Virtual IWAD {len(virtual):,} bytes; sector pack {len(packed):,} bytes; {len(reader.entries)} independent blocks')
    print(f'Memory for directory, 4 cached pages, and 1 input page: {len(reader.entries)*ENTRY.size+5*PAGE:,} bytes plus bookkeeping')


if __name__=='__main__':
    main()

