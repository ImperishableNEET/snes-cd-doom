/* SNES-CD platform for the GPL Doom engine. */
#include "pts_cd.h"
#include "d_main.h"
#include "d_event.h"
#include "d_englsh.h"
#include "doomdef.h"
#include "doomstat.h"
#include "g_game.h"
#include "i_system.h"
#include "i_sound.h"
#include "i_video.h"
#include "m_argv.h"
#include "m_menu.h"
#include "m_random.h"
#include "p_local.h"
#ifdef PTS_SOUND_LBA
#include "s_sound.h"
#endif
#include "v_video.h"
#include "wd_events.h"

#ifndef PTS_START_EPISODE
#define PTS_START_EPISODE 1
#define PTS_START_MAP 1
#endif
#define PTS_TEXT_RAW(x) #x
#define PTS_TEXT(x) PTS_TEXT_RAW(x)

#ifndef PTS_STACK_BYTES
#define PTS_STACK_BYTES 65536
#endif
enum { LEVEL_LBA=256, STACK_BYTES=PTS_STACK_BYTES, SAMPLE_FRAME_RATE=60 };
#ifndef PTS_WAD_LBA
#define PTS_WAD_LBA LEVEL_LBA
#endif
extern byte __bss_end[], __stack_top[], doom_palette[];
extern void PTS_ZoneStats(unsigned *);
extern int PTS_GameRng(void);
#ifdef PTS_OPTICAL_WAD
#include "e1m1_reader.h"
static E1Reader optical_wad;
#ifdef PTS_WARM_BYTES
static _Alignas(4) uint8_t warm_pages[PTS_WARM_BYTES];
static const uint8_t page_plan[]={PTS_WARM_PAGES};
#endif
#ifdef PTS_BAKED_BYTES
static _Alignas(4) uint8_t baked_pages[PTS_BAKED_BYTES];
static const uint8_t baked_plan[]={PTS_BAKED_PAGES};
#endif
#ifdef PTS_SOUND_LBA
extern int PTS_LoadSound(E1ReadSectors read, void *staging);
#endif
#else
static byte *wad;
#endif
static unsigned time_tics;
static unsigned pads_previous;
static unsigned exited;

struct trace {
 unsigned phase, pack_start, pack_bytes, request_tick, complete_tick, reads;
 unsigned pictures, tic, level_tic, x, y, angle, health, kills, items;
 unsigned zone_bytes, free_total, free_largest, resident, max_resident, rng;
 unsigned last_picture_tick, retries, max_picture_ticks, over_budget, ammo;
 char error[160];
 unsigned zone_request, zone_sample;
};
static volatile struct trace *const telemetry = (void *)0x400;

#ifdef PTS_STACK_GUARD
static volatile uint32_t *stack_guard(void) {
 return (volatile uint32_t *)((uintptr_t)__stack_top-STACK_BYTES);
}

#define STACK_GUARD_WORD UINT32_C(0x5354434b)
static void check_stack_guard(void) {
 if(*stack_guard()!=STACK_GUARD_WORD){
  static const char message[]="Guest stack overflow (stack guard corrupted)";
  for(unsigned i=0;i<sizeof message;i++)telemetry->error[i]=message[i];
  telemetry->phase=255;
  for(;;)pts_wait_frame();
 }
}
#endif

#ifdef PTS_OPTICAL_WAD
int wd_wad_size(void) { return optical_wad.virtual_bytes; }

#ifdef PTS_FIXED_TICS
static void capture_during_read(void);
#endif
static int read_sectors(void *disc, uint32_t lba, uint32_t sectors, void *output) {
 (void)disc;
 const uint32_t read[]={lba,sectors,(uintptr_t)output};
 telemetry->reads++;
 pts_submit(PTS_READ_SECTORS,read,3);
 while(PTS_MMIO[PTS_CD_BUSY]){
#ifdef PTS_STACK_GUARD
  check_stack_guard();
#endif
  pts_wait_frame();
#ifdef PTS_FIXED_TICS
  capture_during_read();
#endif
 }
 return PTS_MMIO[0xb4/4]==1 ? 0 : -1;
}

void PTS_ReadWad(unsigned offset, void *out, unsigned size) {
#ifdef PTS_BAKED_SPRITES
 register unsigned trace_offset __asm__("$4")=offset;
 register unsigned trace_size __asm__("$5")=size;
 __asm__ volatile ("sll $0, $0, 16" :: "r"(trace_offset), "r"(trace_size) : "memory");
#endif
 if(e1_read(&optical_wad,offset,out,size)!=E1_SUCCESS)
  I_Error("Optical WAD read failed at %u (%u bytes)",offset,size);
}
#else
const uint8_t *wd_wad_data(void) { return wad; }
int wd_wad_size(void) { return WAD_BYTES; }
#endif

byte *I_ZoneBase(int *size) {
 uintptr_t start=((uintptr_t)__bss_end+15)&~15u;
#ifdef PTS_OPTICAL_WAD
 *size=(uintptr_t)__stack_top-STACK_BYTES-start;
#else
 *size=(uintptr_t)wad-start;
#endif
 return (byte *)start;
}
int I_GetHeapSize(void) { int size; I_ZoneBase(&size); return size; }
void I_Tactile(int on, int off, int total) {}
ticcmd_t *I_BaseTiccmd(void) { static ticcmd_t cmd; return &cmd; }
void I_Init(void) { I_InitSound(); }
void I_BeginRead(void) {}
void I_EndRead(void) {}
void I_WaitVBL(int count) {}
int I_GetTime(void) {return time_tics;}
void I_AdvanceTime(void) {time_tics++;}
void I_Quit(void) {for (;;) pts_wait_frame();}
void I_Error(char *fmt, ...) {
 char message[160];
 va_list args;
 va_start(args,fmt);
 vsnprintf(message,sizeof message,fmt,args);
 va_end(args);
 for(unsigned i=0;i<sizeof message;i++){
  telemetry->error[i]=message[i];
  if(!message[i])break;
 }
 telemetry->phase=255;
 I_Quit();
}
void I_Info(char *fmt, ...) {}
void I_Warning(char *fmt, ...) {}
int I_SaveGame(char const *name,void *data,int length){return -1;}
int I_LoadGame(char const *name,byte **buffer){return 0;}
int I_ReadSaveString(char const *name,char *data,int length){return -1;}

enum { CAMPAIGN_MAGIC=0x50544331u, CAMPAIGN_OUT=0xd00, CAMPAIGN_IN=0xd80 };
typedef struct {
 unsigned magic, secret, health, armor, armor_type, backpack, owned, ready;
 unsigned ammo[NUMAMMO], max_ammo[NUMAMMO];
} CampaignState;
_Static_assert(sizeof(CampaignState)==64,"campaign checkpoint layout");

static void store_campaign(int secret) {
 const player_t *p=&players[consoleplayer];
 volatile CampaignState *state=(void *)CAMPAIGN_OUT;
 state->secret=!!secret;
 state->health=p->health>0?p->health:1;
 state->armor=p->armorpoints;
 state->armor_type=p->armortype;
 state->backpack=p->backpack;
 state->owned=0;
 for(unsigned i=0;i<NUMWEAPONS;i++)if(p->weaponowned[i])state->owned|=1u<<i;
 state->ready=p->readyweapon;
 for(unsigned i=0;i<NUMAMMO;i++){
  state->ammo[i]=p->ammo[i];
  state->max_ammo[i]=p->maxammo[i];
 }
 state->magic=CAMPAIGN_MAGIC;
}

#ifdef PTS_OPTICAL_WAD
static void restore_campaign(void) {
 const volatile CampaignState *state=(const void *)CAMPAIGN_IN;
 player_t *p=&players[consoleplayer];
 if(state->magic!=CAMPAIGN_MAGIC||!p->mo)return;
 if(state->health<1||state->health>200||state->armor>200||state->armor_type>2||
    state->ready>=NUMWEAPONS||!(state->owned&(1u<<state->ready)))return;
 for(unsigned i=0;i<NUMAMMO;i++)if(state->ammo[i]>state->max_ammo[i]||state->max_ammo[i]>600)return;
 p->health=p->mo->health=state->health;
 p->armorpoints=state->armor;
 p->armortype=state->armor_type;
 p->backpack=!!state->backpack;
 for(unsigned i=0;i<NUMWEAPONS;i++)p->weaponowned[i]=!!(state->owned&(1u<<i));
 p->readyweapon=state->ready;
 for(unsigned i=0;i<NUMAMMO;i++){
  p->ammo[i]=state->ammo[i];
  p->maxammo[i]=state->max_ammo[i];
 }
 P_SetupPsprites(p);
}
#endif

void PTS_Exit(int secret) {
 store_campaign(secret);
 exited=1;
#ifdef PTS_OPTICAL_WAD
 if(PTS_MMIO[PTS_CD_AUDIO_TRACKS])PTS_MMIO[PTS_COMMAND]=PTS_CD_STOP;
#endif
}

enum { EXT_MENU=1, EXT_CONFIRM=2, EXT_NEXT=4, EXT_PREVIOUS=8, EXT_TRACK=16 };

#ifdef PTS_OPTICAL_WAD
/* Browser-to-guest boot options, then guest-to-browser menu requests. */
#define MENU_WORD(offset) (*(volatile unsigned *)(0xdc0u+(offset)))
#define MENU_TYPED_READY 2u
#define MENU_MUSIC_SWAP 1u
#define MENU_MUSIC_UNAVAILABLE 101u
static unsigned started;

int PTS_SkipEpisodeMenu(void) { return MENU_WORD(8)==1; }

int PTS_RequestNewGame(int skill, int episode) {
 if(!MENU_WORD(0))return 0;
 MENU_WORD(16)=skill;
 MENU_WORD(20)=episode;
 MENU_WORD(12)=1;
 return 1;
}

int PTS_ReturnToTitle(void) {
 if(MENU_WORD(0)!=2||!started)return 0;
 MENU_WORD(12)=2;
 return 1;
}
#endif

static void input(unsigned pad, unsigned extra) {
#ifdef PTS_OPTICAL_WAD
 /* Two pad chords carry menu actions without changing the SNES pad ABI. */
 static const unsigned keys[]={KEY_RCTRL,KEY_RSHIFT,0,0,KEY_UPARROW,KEY_DOWNARROW,
  KEY_LEFTARROW,KEY_RIGHTARROW,' ',KEY_TAB,',','.',KEY_ESCAPE,KEY_ENTER,'=','-'};
 if((pad&0x20e)==0x206)pad=(pad&~0x206u)|(menuactive?1u<<13:0u);
 if((pad&0x20e)==6){
  pad&=~6u;
  if(automapactive)pad|=1u<<15;
 }
 if(automapactive&&(pad&1))pad=(pad&~1u)|(1u<<14);
 if((pad&0x204)==0x204)pad=(pad&~0x204u)|(1u<<12);
 if((pad&12)==12)pad=(pad&~12u)|(1u<<13);
 if(extra&EXT_MENU)pad|=1u<<12;
 if((extra&EXT_CONFIRM)||(menuactive&&(extra&EXT_PREVIOUS)))pad|=1u<<13;
 if(automapactive&&(extra&EXT_NEXT))pad|=1u<<15;
 if(menuactive){
  if(pad&256)pad=(pad&~256u)|(1u<<13);
  if(pad&2)pad=(pad&~2u)|(1u<<12);
 }
#else
 static const unsigned keys[]={KEY_RCTRL,KEY_RALT,0,0,KEY_UPARROW,KEY_DOWNARROW,KEY_LEFTARROW,KEY_RIGHTARROW,' ',KEY_TAB,',','.'};
#endif
 unsigned changes=pad^pads_previous;
 for(unsigned bit=0;bit<sizeof keys/sizeof *keys;bit++){
  unsigned flag=1<<bit;
  if(keys[bit]&&(changes&flag)){
   event_t event={.type=pad&flag?ev_keydown:ev_keyup,.data1=keys[bit]};
   D_PostEvent(&event);
  }
 }
 pads_previous=pad;
}

static void publish(void) {
#ifdef PTS_STACK_GUARD
 check_stack_guard();
#endif
 telemetry->tic=gametic;
 telemetry->level_tic=leveltime;
 if(players[0].mo){
  telemetry->x=players[0].mo->x;
  telemetry->y=players[0].mo->y;
  telemetry->angle=players[0].mo->angle;
 }
 telemetry->health=players[0].health;
 telemetry->kills=players[0].killcount;
 telemetry->items=players[0].itemcount;
 telemetry->ammo=players[0].ammo[am_clip];
#ifdef PTS_REQUEST_ZONE_STATS
 const unsigned zone_request=telemetry->zone_request;
 if(zone_request!=telemetry->zone_sample){
#endif
  unsigned stats[3];
  PTS_ZoneStats(stats);
  telemetry->free_total=stats[0];
  telemetry->free_largest=stats[1];
  telemetry->resident=stats[2];
  if(stats[2]>telemetry->max_resident)telemetry->max_resident=stats[2];
#ifdef PTS_REQUEST_ZONE_STATS
  telemetry->zone_sample=zone_request;
 }
#endif
 telemetry->rng=PTS_GameRng();
}

#ifdef PTS_FIXED_TICS
/* The 65C816 publishes an input sample each VBlank even during a long draw. */
enum { HEARTBEAT=8, P1_LOW_HISTORY=0x800, P1_HIGH_HISTORY=0x900,
 P2_LOW_HISTORY=0xa00, P2_HIGH_HISTORY=0xb00, P3_HISTORY=0xc00 };
struct cadence_trace {
 unsigned enabled, anchor, last_frame, tics, max_pending_frames, state_hash;
 unsigned test_render_wait;
};
static volatile struct cadence_trace *const cadence = (void *)0x600;
extern void D_ProcessEvents(void);
extern void D_Display(void);

static unsigned input_at(unsigned newest, unsigned current, unsigned target, unsigned low, unsigned high) {
 unsigned age=current-target;
 unsigned index=(newest-age)&255;
 return PTS_SHARED(uint8_t,low+index) | (unsigned)PTS_SHARED(uint8_t,high+index)<<8;
}

#ifdef PTS_OPTICAL_WAD
enum { CAPTURE_CAPACITY=512, CAPTURE_MASK=CAPTURE_CAPACITY-1 };
typedef struct {
 unsigned captured;
 uint16_t pad[CAPTURE_CAPACITY], pointer[CAPTURE_CAPACITY];
 uint8_t extended[CAPTURE_CAPACITY];
} InputCapture;
static InputCapture *input_capture;

static inline unsigned capture_clock(unsigned *newest) {
 unsigned frame;
 do {
  frame=PTS_MMIO[PTS_FRAME];
  *newest=PTS_SHARED(uint8_t,HEARTBEAT);
 } while(frame!=PTS_MMIO[PTS_FRAME]);
 return frame;
}

static void capture_until(unsigned frame, unsigned newest) {
 InputCapture *input=input_capture;
 const unsigned available=frame-input->captured;
 if(available>255)I_Error("Supervisor input history expired: %u frames",available);
 if(frame-cadence->last_frame>CAPTURE_CAPACITY)
  I_Error("Guest input capture exhausted: %u frames",frame-cadence->last_frame);
 while(input->captured!=frame){
  const unsigned target=++input->captured;
  const unsigned slot=target&CAPTURE_MASK;
  input->pad[slot]=input_at(newest,frame,target,P1_LOW_HISTORY,P1_HIGH_HISTORY);
  input->pointer[slot]=input_at(newest,frame,target,P2_LOW_HISTORY,P2_HIGH_HISTORY);
  input->extended[slot]=PTS_SHARED(uint8_t,P3_HISTORY+((newest-(frame-target))&255));
 }
}

static void capture_during_read(void) {
 if(input_capture&&telemetry->phase==3){
  unsigned newest;
  const unsigned frame=capture_clock(&newest);
  capture_until(frame,newest);
 }
}
#endif

static void digest_state(void) {
 unsigned hash=cadence->state_hash;
 const player_t *player=&players[0];
 const mobj_t *actor=player->mo;
 const unsigned fields[]={
  leveltime, actor?(unsigned)actor->x:0, actor?(unsigned)actor->y:0,
  actor?actor->angle:0, player->health, player->killcount, player->itemcount,
  player->ammo[am_clip], PTS_GameRng()
 };
 for(unsigned i=0;i<sizeof fields/sizeof *fields;i++)hash=(hash^fields[i])*16777619u;
 cadence->state_hash=hash;
}

static void run_game_tic(unsigned pad, int mouse, unsigned extra) {
#ifdef PTS_OPTICAL_WAD
 const unsigned letter=MENU_WORD(24);
 if(letter){
  MENU_WORD(24)=0;
  event_t key={.type=ev_keydown,.data1=letter};
  D_PostEvent(&key);
 }
 const unsigned typed=MENU_WORD(36);
 unsigned weapon_key=0;
 if(typed){
  MENU_WORD(36)=0;
  if(gamestate==GS_LEVEL&&!menuactive){
   if(typed>='1'&&typed<='7')weapon_key=typed;
   else if((typed>='a'&&typed<='z')||typed=='~'){
    event_t key={.type=ev_typechar,.data1=typed};
    D_PostEvent(&key);
   }
  }
 }
 static unsigned cycle_held;
 const unsigned cycle=(extra&EXT_NEXT)?1u:(extra&EXT_PREVIOUS)?2u:
  ((pad&0x20e)==6)?1u:((pad&0x20e)==0x206)?2u:0u;
 if(cycle&&cycle!=cycle_held&&!automapactive&&!(menuactive&&cycle==2)){
  player_t *player=&players[consoleplayer];
  if(player->mo&&player->health>0){
   unsigned weapon=player->pendingweapon==wp_nochange?player->readyweapon:player->pendingweapon;
   for(unsigned step=1;step<NUMWEAPONS;step++){
    const unsigned next=(weapon+(cycle==1?step:NUMWEAPONS-step))%NUMWEAPONS;
    const int available=(next!=wp_supershotgun||gamemode==commercial)&&
      (gamemode!=shareware||(next!=wp_plasma&&next!=wp_bfg));
    if(available&&player->weaponowned[next]){
     player->pendingweapon=(weapontype_t)next;
     break;
    }
   }
  }
 }
 cycle_held=cycle;
#endif
 input(pad,extra);
 if(mouse){
  if(mouse>2047)mouse=2047;
  if(mouse< -2048)mouse=-2048;
  event_t move={.type=ev_mouse,.data2=mouse};
  D_PostEvent(&move);
 }
 I_StartTic();
 D_ProcessEvents();
 ticcmd_t *command=&netcmds[consoleplayer][gametic%BACKUPTICS];
#ifdef PTS_OPTICAL_WAD
 extern boolean gamekeydown[];
 if(weapon_key&&!menuactive)gamekeydown[weapon_key]=true;
#endif
 G_BuildTiccmd(command);
#ifdef PTS_OPTICAL_WAD
 if(weapon_key)gamekeydown[weapon_key]=false;
#endif
 extern boolean advancedemo;
 extern void D_DoAdvanceDemo(void);
 if(advancedemo)D_DoAdvanceDemo();
 M_Ticker();
 G_Ticker();
#ifdef PTS_OPTICAL_WAD
 MENU_WORD(32)=gamestate==GS_LEVEL&&!menuactive?MENU_TYPED_READY:1u;
#endif
#ifdef PTS_SOUND_LBA
 if(players[consoleplayer].mo)S_UpdateSounds(players[consoleplayer].mo);
#endif
 gametic++;
 maketic++;
 time_tics++;
 cadence->tics++;
 digest_state();
}

static void reset_cadence(unsigned frame) {
 cadence->enabled=1;
 cadence->anchor=frame;
 cadence->last_frame=frame;
 cadence->tics=0;
 cadence->max_pending_frames=0;
 cadence->state_hash=2166136261u;
#ifdef PTS_OPTICAL_WAD
 input_capture->captured=frame;
#endif
}

static void show_picture(unsigned draw_start) {
 wipegamestate=gamestate;
 D_Display();
 event_buffer_clear();
#ifdef PTS_OPTICAL_WAD
 /* Zero means no HUD weapon. Report the equipped weapon, never a pending swap. */
 if(MENU_WORD(0)==2&&gamestate==GS_LEVEL)
  MENU_WORD(48)=1u+players[consoleplayer].readyweapon;
#endif
 /* Tests may add render-only delay without changing the game workload. */
 const unsigned extra_delay=cadence->test_render_wait;
 for(unsigned i=0;i<extra_delay&&i<30;i++)pts_wait_frame();
 const uint32_t indexed[]={(uintptr_t)screens[0],(uintptr_t)doom_palette,SCREENWIDTH,SCREENHEIGHT};
 pts_submit((enum pts_command)17,indexed,4);
 PTS_MMIO[PTS_COMMAND]=PTS_FLIP;
 const unsigned end=PTS_MMIO[PTS_FRAME];
 unsigned elapsed=end-draw_start+1;
 if(elapsed>telemetry->max_picture_ticks)telemetry->max_picture_ticks=elapsed;
 if(elapsed>3)telemetry->over_budget++;
 telemetry->last_picture_tick=end;
}

#ifdef PTS_OPTICAL_WAD
static unsigned selected_track=2;

static void play_music(void) {
 const uint32_t play[]={selected_track,0,1};
 pts_submit(PTS_CD_PLAY,play,3);
}

static unsigned load_view(unsigned pad, int carry_inventory, int keep_music) {
 extern void PTS_PrefetchCombat(void);
 telemetry->phase=2;
 const unsigned music=PTS_MMIO[PTS_CD_AUDIO_TRACKS];
 if(!keep_music&&music&&telemetry->pictures)PTS_MMIO[PTS_COMMAND]=PTS_AUDIO_STOP_ALL;
 run_game_tic(pad,0,0);
 const unsigned title=gamestate==GS_DEMOSCREEN;
 if(!title){
  if(carry_inventory)restore_campaign();
  /* Level setup clears Doom's key state. Re-send held keys on the first
     live tic instead of relying on the pre-load input mask. */
  pads_previous=0;
  PTS_PrefetchCombat();
 }
 show_picture(PTS_MMIO[PTS_FRAME]);
 unsigned play=title?MENU_WORD(28):selected_track;
 if(!keep_music && play>=2 && play<music+2){
  const uint32_t cue[]={play,0,1};
  pts_submit(PTS_CD_PLAY,cue,3);
  /* Keep the loading screen up during the seek to the soundtrack. */
  while(!(PTS_MMIO[PTS_CD_STATE]&16u))pts_wait_frame();
 }
 const unsigned frame=PTS_MMIO[PTS_FRAME];
 cadence->anchor=frame;
 cadence->last_frame=frame;
 input_capture->captured=frame;
 publish();
 telemetry->pictures++;
 telemetry->phase=3;
 return frame+3;
}

static unsigned prepare_view(unsigned pad) { return load_view(pad,1,0); }
#endif

static void run_fixed_tics(void) {
 unsigned anchor=PTS_MMIO[PTS_FRAME], next_picture=anchor, phase=0, old_pad=0, old_extra=0;
 int mouse=0;
#ifdef PTS_OPTICAL_WAD
 InputCapture io_input;
 input_capture=&io_input;
#endif
 reset_cadence(anchor);
#ifdef PTS_OPTICAL_WAD
 /* Initial level setup and first-view cache fills happen before the input clock starts. */
 next_picture=prepare_view(0);
#else
 run_game_tic(0,0,0);
#endif
 telemetry->phase=3;
 for(;;){
#ifdef PTS_OPTICAL_WAD
  if(MENU_WORD(40)==MENU_MUSIC_SWAP){
   /* No engine data reads can start during the continuation-disc spin-up. */
   MENU_WORD(44)=1;
   while(MENU_WORD(40)==MENU_MUSIC_SWAP)pts_wait_frame();
   const unsigned cue=MENU_WORD(40);
   MENU_WORD(40)=0;
   MENU_WORD(44)=0;
   if(cue>=2&&cue<PTS_MMIO[PTS_CD_AUDIO_TRACKS]+2){
    selected_track=cue;
    play_music();
    players[consoleplayer].message=STSTR_MUS;
   }else players[consoleplayer].message=STSTR_NOMUS;
   cadence->last_frame=PTS_MMIO[PTS_FRAME];
   input_capture->captured=cadence->last_frame;
   next_picture=cadence->last_frame;
  }else if(MENU_WORD(40)==MENU_MUSIC_UNAVAILABLE){
   MENU_WORD(40)=0;
   players[consoleplayer].message=STSTR_NOMUS;
  }
#endif
#ifdef PTS_OPTICAL_WAD
  unsigned newest;
  const unsigned frame=capture_clock(&newest);
#else
  const unsigned frame=PTS_MMIO[PTS_FRAME];
  const unsigned newest=PTS_SHARED(uint8_t,HEARTBEAT);
#endif
  unsigned drained=cadence->last_frame;
  unsigned pending=frame-drained;
#ifdef PTS_OPTICAL_WAD
  capture_until(frame,newest);
#else
  if(pending>255)I_Error("Input ring overrun: %u frames",pending);
#endif
  if(pending>cadence->max_pending_frames)cadence->max_pending_frames=pending;
  /* A Doom tic can wait for CD data. Snapshot the pending input before that
     wait so a live heartbeat or an overwritten entry cannot change history. */
#ifndef PTS_OPTICAL_WAD
  uint16_t pads[255], pointers[255];
  uint8_t extended[255];
  for(unsigned i=0;i<pending;i++){
   const unsigned target=drained+i+1;
   pads[i]=input_at(newest,frame,target,P1_LOW_HISTORY,P1_HIGH_HISTORY);
   pointers[i]=input_at(newest,frame,target,P2_LOW_HISTORY,P2_HIGH_HISTORY);
   extended[i]=PTS_SHARED(uint8_t,P3_HISTORY+((newest-(frame-target))&255));
  }
  unsigned input_index=0;
#endif
#ifdef PTS_FRESH_PICTURES
  unsigned fresh=0;
#endif
  while(drained!=frame){
   ++drained;
#ifdef PTS_OPTICAL_WAD
   const unsigned slot=drained&CAPTURE_MASK;
   const unsigned pad=io_input.pad[slot];
   const unsigned pointer=io_input.pointer[slot]&4095u;
   const unsigned extra=io_input.extended[slot];
#else
   const unsigned pad=pads[input_index];
   const unsigned pointer=pointers[input_index]&4095u;
   const unsigned extra=extended[input_index++];
#endif
   mouse+=(int)(pointer^2048u)-2048;
   cadence->last_frame=drained;
   if((pad&12)==8&&(old_pad&12)!=8){
    G_DeferedInitNew(sk_medium,PTS_START_EPISODE?PTS_START_EPISODE:1,PTS_START_MAP);
    telemetry->retries++;
    telemetry->phase=3;
    exited=0;
    reset_cadence(drained);
    phase=0;
    mouse=0;
    next_picture=drained;
#ifdef PTS_OPTICAL_WAD
    next_picture=load_view(pad,0,0);
    old_pad=pad;
    old_extra=extra;
    break;
#else
    run_game_tic(pad,0,0);
#endif
   }else if(!exited){
#ifdef PTS_OPTICAL_WAD
    if((((extra&EXT_TRACK)&&!(old_extra&EXT_TRACK))||((pad&0x20e)==4&&(old_pad&0x20e)!=4))&&
       PTS_MMIO[PTS_CD_AUDIO_TRACKS]>1){
     selected_track=selected_track==2?3:2;
     play_music();
    }
#endif
    phase+=35;
    if(phase>=60){
     phase-=60;
#ifdef PTS_OPTICAL_WAD
     /* Vanilla use-to-respawn loads the map from G_Ticker. The disc can
        take longer than the pad history to reload it, just like a boot. */
     if(gamestate==GS_LEVEL&&players[consoleplayer].playerstate==PST_REBORN){
      telemetry->retries++;
      next_picture=load_view(pad,0,1);
      phase=0;
      mouse=0;
      old_pad=pad;
      old_extra=extra;
      break;
     }
#endif
     run_game_tic(pad,mouse,extra);
#ifdef PTS_FRESH_PICTURES
     fresh=1;
#endif
     mouse=0;
    }
   }
   old_pad=pad;
   old_extra=extra;
  }
#ifdef PTS_FRESH_PICTURES
  /* prepare_view already published the initial picture on a retry. */
  unsigned drew=!exited&&fresh&&frame==cadence->last_frame;
#else
  unsigned drew=!exited&&(int)(frame-next_picture)>=0;
#endif
  if(drew){
   const unsigned draw_start=PTS_MMIO[PTS_FRAME];
   next_picture=frame+3;
   show_picture(draw_start);
  }
  publish();
  if(exited)telemetry->phase=4;
  if(drew)telemetry->pictures++;
#ifdef PTS_FRESH_PICTURES
  /* A long draw can leave part of the current tick available. Consume
     newly arrived input now, yielding only when caught up. */
  if(PTS_MMIO[PTS_FRAME]!=cadence->last_frame)continue;
#endif
  pts_wait_frame();
 }
}
#endif

void pts_main(void) {
#ifdef PTS_STACK_GUARD
 *stack_guard()=STACK_GUARD_WORD;
#endif
#ifdef PTS_WIDE_DISPLAY
 const uint32_t display_width=320;
 pts_submit(PTS_DISPLAY_MODE,&display_width,1);
#endif
#ifdef PTS_OPTICAL_WAD
 telemetry->phase=1;
 telemetry->pack_bytes=WAD_BYTES;
 telemetry->zone_bytes=I_GetHeapSize();
 telemetry->request_tick=PTS_MMIO[PTS_FRAME];
 #ifdef PTS_BAKED_BYTES
 const unsigned baked=MENU_WORD(0)!=1;
 if(baked&&read_sectors(NULL,LEVEL_LBA,sizeof baked_pages/E1_SECTOR_BYTES,baked_pages))
  I_Error("Could not read the baked asset extent");
 #endif
 #ifdef PTS_SOUND_LBA
 #ifdef PTS_BAKED_BYTES
 if(PTS_LoadSound(read_sectors,optical_wad.staging))
  I_Error("Could not load optical sample bank");
 #endif
 #endif
 if(e1_open(&optical_wad,read_sectors,NULL,PTS_WAD_LBA)!=E1_SUCCESS)
  I_Error("Could not open optical WAD");
#ifdef PTS_BAKED_BYTES
 if(baked&&e1_bind_baked(&optical_wad,baked_pages,sizeof baked_pages,baked_plan,sizeof baked_plan)!=E1_SUCCESS)
  I_Error("Could not bind the baked asset extent");
#endif
#ifdef PTS_WARM_BYTES
 if(MENU_WORD(0)!=1&&e1_warm(&optical_wad,warm_pages,sizeof warm_pages,page_plan,sizeof page_plan)!=E1_SUCCESS)
  I_Error("Could not preload level art");
#endif
#if defined(PTS_SOUND_LBA) && !defined(PTS_BAKED_BYTES)
 if(PTS_LoadSound(read_sectors,optical_wad.staging))
  I_Error("Could not load optical sample bank");
#endif
#else
 const unsigned sectors=(WAD_BYTES+2047)/2048;
 wad=(byte *)((uintptr_t)__stack_top-STACK_BYTES-sectors*2048);
 telemetry->phase=1;
 telemetry->pack_start=(uintptr_t)wad;
 telemetry->pack_bytes=WAD_BYTES;
 telemetry->zone_bytes=I_GetHeapSize();
 telemetry->request_tick=PTS_MMIO[PTS_FRAME];
 telemetry->reads=1;
 const uint32_t read[]={LEVEL_LBA,sectors,(uintptr_t)wad};
 pts_submit(PTS_READ_SECTORS,read,3);
 while(PTS_MMIO[PTS_CD_BUSY])pts_wait_frame();
 if(PTS_MMIO[0xb4/4]!=1||wad[0]!=73||wad[1]!=87||wad[2]!=65||wad[3]!=68)I_Error("Level pack read failed");
#endif
 telemetry->complete_tick=PTS_MMIO[PTS_FRAME];
 telemetry->phase=2;
 unsigned mix[]={0,65535};
 pts_submit(PTS_PPU_COMPOSE,mix,2);
#if PTS_START_EPISODE
 static char *args[]={"doom","-mode","retail","-skill",NULL,"-warp",PTS_TEXT(PTS_START_EPISODE),PTS_TEXT(PTS_START_MAP),NULL};
#else
 static char *args[]={"doom","-mode","commercial","-skill",NULL,"-warp",PTS_TEXT(PTS_START_MAP),NULL};
#endif
 static char skill_argument[]="3";
#ifdef PTS_OPTICAL_WAD
 if(MENU_WORD(0)&&MENU_WORD(4)<=4)skill_argument[0]='1'+MENU_WORD(4);
#endif
 args[4]=skill_argument;
 myargc=sizeof(args)/sizeof(*args)-1;
#ifdef PTS_OPTICAL_WAD
 if(MENU_WORD(0)==1)myargc=3;
#endif
 myargv=args;
#ifdef PTS_NULL_ACTIONS
 static const unsigned null_actions[]={PTS_NULL_ACTIONS};
 for(unsigned i=0;i<sizeof(null_actions)/sizeof(*null_actions);i++)
  states[null_actions[i]].action.acv=NULL;
#endif
#ifdef PTS_BAKED_SPRITES
 extern boolean precache;
 precache=false;
#endif
 D_DoomMain();
#ifdef PTS_OPTICAL_WAD
 started=1;
 /* Avoid rereading the full precache list on a level restart. */
 extern boolean precache;
 precache=false;
#endif
 I_InitGraphics();
 wipegamestate=gamestate;
#ifdef PTS_FIXED_TICS
 run_fixed_tics();
#else
 telemetry->phase=3;
 unsigned phase=0, old_pad=0;
 for(;;){
  const unsigned start=PTS_MMIO[PTS_FRAME];
  const unsigned pad=PTS_SHARED(uint16_t,0);
  if(((pad&8)&&!(old_pad&8))||exited){
   if((pad&8)&&!(old_pad&8)){
    G_DeferedInitNew(sk_medium,1,1);
    telemetry->retries++;
    telemetry->phase=3;
    exited=0;
    phase=0;
   }else{
    old_pad=pad;
    pts_wait_frame();
    continue;
   }
  }
  old_pad=pad;
  input(pad,0);
  phase+=105;
  time_tics+=phase/60;
  phase%=60;
  D_DoomLoopTick();
  event_buffer_clear();
  if(exited){publish();telemetry->phase=4;pts_wait_frame();continue;}
  const uint32_t indexed[]={(uintptr_t)screens[0],(uintptr_t)doom_palette,SCREENWIDTH,SCREENHEIGHT};
  pts_submit((enum pts_command)17,indexed,4);
  PTS_MMIO[PTS_COMMAND]=PTS_FLIP;
  publish();
  const unsigned end=PTS_MMIO[PTS_FRAME];
  const unsigned elapsed=end-start+1;
  if(elapsed>telemetry->max_picture_ticks)telemetry->max_picture_ticks=elapsed;
  if(elapsed>3)telemetry->over_budget++;
  telemetry->last_picture_tick=end;
  telemetry->pictures++;
  do{pts_wait_frame();}while(PTS_MMIO[PTS_FRAME]-start<3);
 }
#endif
}
