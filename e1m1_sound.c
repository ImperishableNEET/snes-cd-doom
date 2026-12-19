/* Doom effects backed by the SNES-CD's PCM sample RAM and hardware voices. */
#include "doomtype.h"
#include "i_sound.h"
#include "sounds.h"
#include "pts_cd.h"
#include "e1m1_reader.h"

enum { MAX_EFFECTS=127, VOICES=16 };
struct sample { char name[8]; uint32_t offset, length; };
static struct sample samples[MAX_EFFECTS];
static unsigned sample_count, next_voice;
static uint32_t voice_serial;
static int handles[VOICES];

int PTS_LoadSound(E1ReadSectors read, void *staging) {
 const uint32_t *header=staging;
 if(read(NULL,PTS_SOUND_LBA,1,staging))return -1;
 sample_count=header[0];
 if(sample_count>MAX_EFFECTS)return -1;
 memcpy(samples,header+1,sample_count*sizeof(*samples));
 for(unsigned i=0;i<sample_count;i++)
  if(samples[i].offset>PTS_SOUND_BYTES ||
     samples[i].length>PTS_SOUND_BYTES-samples[i].offset)return -1;
 for(unsigned offset=0;offset<PTS_SOUND_BYTES;offset+=E1_BLOCK_BYTES){
  unsigned count=PTS_SOUND_BYTES-offset;
  if(count>E1_BLOCK_BYTES)count=E1_BLOCK_BYTES;
  const unsigned lba=PTS_SOUND_LBA+1+offset/E1_SECTOR_BYTES;
  if(read(NULL,lba,(count+E1_SECTOR_BYTES-1)/E1_SECTOR_BYTES,staging))return -1;
  const uint32_t copy[]={0,(uintptr_t)staging,2,offset,count};
  pts_submit(PTS_DMA,copy,5);
 }
 return 0;
}

int I_GetSfxLumpNum(sfxinfo_t *sfx) {
 if(sfx->link)sfx=sfx->link;
 for(unsigned i=0;i<sample_count;i++)
  if(!strncasecmp(samples[i].name,sfx->name,sizeof samples[i].name))return i;
 return -1;
}

static unsigned gain(int volume) {
 if(volume<=0)return 0;
 return volume>=15?255:volume*255/15;
}

int I_StartSound(int id, int volume, int pan, int pitch, int priority) {
 (void)priority;
 const int index=S_sfx[id].lumpnum;
 if(index<0||index>=sample_count||!samples[index].length)return 0;
 const unsigned slot=next_voice++%VOICES;
 const int handle=(int)((++voice_serial&0x07ffffffu)*VOICES+slot+VOICES);
 handles[slot]=handle;
 unsigned hz=PTS_SOUND_RATE*(unsigned)(pitch>0?pitch:1)/128;
 if(hz<1000)hz=1000;
 const uint32_t play[]={slot,samples[index].offset,samples[index].length,hz,gain(volume),0,pan};
 pts_submit(PTS_SAMPLE_PLAY,play,7);
 return handle;
}

int I_SoundIsPlaying(int handle) {
 const unsigned slot=(unsigned)handle%VOICES;
 return handle>0&&handles[slot]==handle&&(PTS_MMIO[PTS_VOICE_STATE]&(1u<<slot));
}

void I_StopSound(int handle) {
 if(!I_SoundIsPlaying(handle))return;
 const uint32_t stop[]={(unsigned)handle%VOICES};
 pts_submit(PTS_SAMPLE_STOP,stop,1);
}

void I_UpdateSoundParams(int handle,int volume,int pan,int pitch) {
 (void)pitch;
 if(!I_SoundIsPlaying(handle))return;
 const uint32_t mix[]={(unsigned)handle%VOICES,gain(volume),pan};
 pts_submit(PTS_SAMPLE_MIX,mix,3);
}

void I_SetChannels(void) {}
void I_SetSfxVolume(int volume) {}
void I_InitSound(void) {}
void I_UpdateSound(void) {}
void I_SubmitSound(void) {}
void I_ShutdownSound(void) {}

/* Music sequencing is outside this effects build. */
void I_InitMusic(void) {}
void I_ShutdownMusic(void) {}
void I_SetMusicVolume(int volume) {}
int I_RegisterSong(void *data) { return 0; }
void I_PlaySong(int handle,int looping) {}
void I_PauseSong(int handle) {}
void I_ResumeSong(int handle) {}
void I_StopSong(int handle) {}
void I_UnRegisterSong(int handle) {}
int I_QrySongPlaying(int handle) { return 0; }
