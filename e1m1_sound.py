"""Build the E1M1 effects bank from an IWAD and optional sampled replacements."""
import io
import struct
import wave

from level import lumps, name8

RATE = 4900
SECTOR = 2048
CAPACITY = 256 * 1024
EFFECTS = ('PISTOL SHOTGN SGCOCK SAWUP SAWIDL SAWFUL SAWHIT RLAUNC RXPLOD FIRSHT FIRXPL '
           'PSTART PSTOP DOROPN DORCLS STNMOV SWTCHN SWTCHX PLPAIN DMPAIN POPAIN SLOP '
           'ITEMUP WPNUP OOF TELEPT POSIT1 POSIT2 POSIT3 BGSIT1 BGSIT2 SGTSIT SGTATK '
           'CLAW PLDETH PDIEHI PODTH1 PODTH2 PODTH3 BGDTH1 BGDTH2 SGTDTH POSACT BGACT '
           'DMACT NOWAY BAREXP PUNCH TINK BDOPN BDCLS GETPOW PLASMA BFG').split()


def downsample(samples, rate):
    """Box-filter signed 8-bit source samples to the hardware playback rate."""
    converted = bytearray()
    for i in range(len(samples) * RATE // rate):
        start, stop = i * rate // RATE, (i + 1) * rate // RATE
        converted.append(sum(samples[start:stop]) // (stop - start) & 0xFF)
    return converted


def decode_effect(raw, key):
    if raw.startswith(b'RIFF'):
        try:
            with wave.open(io.BytesIO(raw)) as effect:
                channels = effect.getnchannels()
                width = effect.getsampwidth()
                rate = effect.getframerate()
                frame_bytes = channels * width
                frame_count = effect.getnframes()
                pcm = effect.readframes(frame_count)
        except (wave.Error, EOFError) as error:
            raise ValueError(f'Invalid WAV effect {key}') from error
        if rate < RATE or len(pcm) != frame_bytes * frame_count:
            raise ValueError(f'Invalid WAV sample rate or length in {key}')
        # WAV stores unsigned 8-bit or signed little-endian 16/24/32-bit PCM.
        # Summing full-precision samples before shifting preserves quiet detail.
        midpoint = 128 if width == 1 else 0
        shift = 8 * (width - 1)
        mono = [
            (sum(int.from_bytes(pcm[frame + channel:frame + channel + width],
                                'little', signed=width > 1)
                 for channel in range(0, frame_bytes, width)) // channels - midpoint) >> shift
            for frame in range(0, len(pcm), frame_bytes)
        ]
        return downsample(mono, rate)

    if len(raw) < 8:
        raise ValueError(f'Invalid DMX effect {key}')
    encoding, rate, count = struct.unpack_from('<HHI', raw)
    # DMX padded samples have 16 guard bytes on each side.
    if encoding != 3 or rate < RATE or not 32 < count <= len(raw) - 8:
        raise ValueError(f'Invalid DMX effect {key}')
    return downsample([sample - 128 for sample in raw[24:8 + count - 16]], rate)


def sound_bank(wad, effects_wad=None):
    resources = dict(lumps(wad))
    if effects_wad is not None:
        replacements = dict(lumps(effects_wad))
        resources.update({name.upper(): raw for name, raw in replacements.items()
                          if name.upper().startswith('DS') and raw})
    directory = bytearray()
    samples = bytearray()
    for effect in EFFECTS:
        key = 'DS' + effect
        raw = resources.get(key)
        if not raw:
            continue
        converted = decode_effect(raw, key)
        directory.extend(struct.pack('<8sII', name8(effect), len(samples), len(converted)))
        samples.extend(converted)
    if len(samples) > CAPACITY or len(directory) + 4 > SECTOR:
        raise ValueError(f'E1M1 sample bank exceeds the device capacity ({len(samples)} bytes)')
    return (struct.pack('<I', len(directory) // 16) + directory).ljust(SECTOR, b'\0') + samples
