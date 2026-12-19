"""Make the original Relay Service map and its minimal Freedoom resource WAD."""
import struct

def lumps(data):
    count, directory = struct.unpack_from('<II', data, 4)
    for offset, length, name in struct.iter_unpack('<II8s', data[directory:directory + count*16]):
        yield name.rstrip(b'\0').decode('ascii'), data[offset:offset+length]

def name8(name):
    return name.encode('ascii').ljust(8,b'\0')

def relay_map():
    xs = [0, 256, 288, 544, 576, 832]
    ceiling = [128, 0, 128, 0, 144]
    vertices = [(x,y) for x in xs for y in (0,192)]
    lines, sides, segments, subsectors, sectors, nodes = [], [], [], [], [], []
    line_index = {}
    walls = ['STARTAN3','TEKWALL4','BROWN1','TEKWALL4','STARTAN3']
    for room in range(5):
        left, right = room*2,(room+1)*2
        polygon = [left,left+1,right+1,right]
        subsectors.append((4,len(segments)))
        for edge,(a,b) in enumerate(zip(polygon, polygon[1:]+polygon[:1])):
            shared = edge==2 and room<4 or edge==0 and room>0
            side = len(sides)
            exit_switch = room==4 and edge==2
            texture = 'SW1BRCOM' if exit_switch else walls[room]
            sides.append(struct.pack('<hh8s8s8sH',0,0,name8('BIGDOOR2' if shared else '-'),
                        name8('-'),name8('-' if shared else texture),room))
            if (b,a) in line_index:
                index = line_index[b,a]
                lines[index][6] = side
                reverse = 1
            else:
                index = len(lines)
                line_index[a,b] = index
                lines.append([a,b,4 if shared else 1,1 if shared else 11 if exit_switch else 0,0,side,65535])
                reverse = 0
            segments.append((a,b,[16384,0,49152,32768][edge],index,reverse,0))
        sectors.append(struct.pack('<hh8s8shhh',0,ceiling[room],name8('FLOOR0_1'),
                                    name8('CEIL3_5'),[192,160,160,144,224][room],0,0))
    for boundary in range(1,5):
        x = xs[boundary]
        right = [192,0,x,xs[boundary+1]]
        left = [192,0,xs[0],x]
        children = [0x8000|boundary, 0x8000 if boundary==1 else boundary-2]
        nodes.append(struct.pack('<12h2H',x,0,0,192,*right,*left,*children))
    things = [(56,96,0,1,7),(168,96,180,3004,7),(310,96,0,2007,7),
              (382,96,180,3004,7),(650,96,0,2011,7)]
    width,height = 8,2
    offset = 4+width*height
    blockmap = [0,0,width,height]+[offset]*(width*height)+[0,*range(len(lines)),65535]
    def records(fmt, values):
        return b''.join(struct.pack(fmt,*row) for row in values)
    return [
        ('E1M1',b''), ('THINGS',records('<5h',things)), ('LINEDEFS',records('<7H',lines)),
        ('SIDEDEFS',b''.join(sides)), ('VERTEXES',records('<2h',vertices)),
        ('SEGS',records('<6H',segments)), ('SSECTORS',records('<2H',subsectors)),
        ('NODES',b''.join(nodes)),('SECTORS',b''.join(sectors)),('REJECT',bytes(4)),
        ('BLOCKMAP',struct.pack(f'<{len(blockmap)}H',*blockmap))
    ]

def pack(wad, variant=False):
    source = dict(lumps(wad))
    patches = source['PNAMES']
    patch_names = [patches[i:i+8].rstrip(b'\0').decode('ascii') for i in range(4,len(patches),8)]
    selected = {'SKY1','STARTAN3','TEKWALL4','BROWN1','SW1BRCOM','SW2BRCOM','BIGDOOR2'}
    textures = []
    used_patches = []
    for name in ['TEXTURE1','TEXTURE2']:
        raw = source.get(name)
        if not raw:
            continue
        count, = struct.unpack_from('<I',raw)
        for offset in struct.unpack_from(f'<{count}I',raw,4):
            if raw[offset:offset+8].rstrip(b'\0').decode() not in selected:
                continue
            patch_count, = struct.unpack_from('<H',raw,offset+20)
            definition = bytearray(raw[offset:offset+22+10*patch_count])
            for i in range(patch_count):
                slot = 26+10*i
                old, = struct.unpack_from('<H',definition,slot)
                patch = patch_names[old]
                if patch not in used_patches:
                    used_patches.append(patch)
                struct.pack_into('<H',definition,slot,used_patches.index(patch))
            textures.append(definition)
    # Relay contains a single sky. Alias the stock episode sky lookup names.
    sky = next(item for item in textures if item[:8] == name8('SKY1'))
    for name in ('SKY2','SKY3','SKY4'):
        textures.append(bytearray(name8(name) + sky[8:]))
    # The engine reserves texture index zero as the no-texture value.
    textures.insert(0, bytearray(textures[0]))
    textures[0][:8] = name8('NULLTEX')
    cursor = 4+4*len(textures)
    offsets = []
    for item in textures:
        offsets.append(cursor)
        cursor += len(item)
    definitions = struct.pack(f'<{1+len(offsets)}I',len(offsets),*offsets)+b''.join(textures)
    flat_names = ('FLOOR0_1','CEIL3_5','F_SKY1')
    core = [(key,source[key]) for key in ['PLAYPAL','COLORMAP']]
    core.extend([('PNAMES', struct.pack('<I',len(used_patches))+b''.join(name8(p) for p in used_patches)),
                 ('TEXTURE1',definitions)])
    core.extend((key, source[key]) for key in used_patches)
    core += [('F_START',b'')]+[(key,source[key]) for key in flat_names]+[('F_END',b'')]
    sprites = ['POSS','PISG','PISF','BON1','CLIP','STIM','BLUD','PUFF']
    core += [('S_START',b'')]+[(k,v) for k,v in source.items() if 6<=len(k)<=8 and any(k.startswith(s) for s in sprites) and k!='PLAYPAL']+[('S_END',b'')]
    core += [(k,v) for k,v in source.items() if k.startswith(('STCFN','STTNUM','STYSNUM','STKEYS','STGNUM','STF')) or k in {'STBAR','STTPRCNT','STTMINUS','STARMS','M_PAUSE'}]
    map_data = relay_map()
    if variant:
        # A visible wall changes while the IWAD length and executable stay fixed.
        map_data = [(k,v.replace(name8('STARTAN3'),name8('TEKWALL4')) if k=='SIDEDEFS' else v) for k,v in map_data]
    core += map_data
    output = bytearray(b'IWAD'+bytes(8))
    directory = bytearray()
    for key, data in core:
        output.extend(bytes((-len(output))%4))
        directory.extend(struct.pack('<2I8s',len(output),len(data),name8(key)))
        output.extend(data)
    struct.pack_into('<2I',output,4,len(core),len(output))
    output.extend(directory)
    return bytes(output)
