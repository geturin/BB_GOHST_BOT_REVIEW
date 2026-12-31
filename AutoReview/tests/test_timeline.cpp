// Deterministic doubles. Compile this file against the actual inl, not a copy.
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <memory>
#include <mutex>
#include <vector>
struct CharData {
 int charIndex;
 int position_x=42,position_y=6,currentHP=1200,heatMeter=24,actionTime=45,hitstun=0,blockstun=1,facingLeft=0;
 char currentAction[32]="NmlAtk5A";
} p1{0}, p2{1}, save1{0}, save2{1};
bool big=true,corrupt=false;
unsigned counter=23, savedCounter=0;
namespace LargeAddressAware { bool HasLargeAddressSpace(){return big;} }
struct Actor { CharData* p; CharData* GetData(){return p;} bool IsCharDataNullPtr(){return !p;} };
struct Count { int n=5; void clear_count(){n=0;} } count;
struct Rewind { Count* snap_apparatus_replay_rewind=&count; bool rec=true;
 std::vector<int> frame_checkpoints{7},frame_checkpoints_clipped{8}; int rewind_pos=3;
} rewindObject;
struct Interfaces { Actor player1{&p1},player2{&p2}; Rewind* pReplayRewindManager=&rewindObject; } g_interfaces;
constexpr int MatchState_Fight=3;
int phase=3, net=-1, frame=100, play=1, saved=0, watches=0, moves=0, restores=0, invalid=0;
int resets=0, loads=0, stops=0, memoryTick=0, savedTick=0, roundNum=1, g_pbOffset=-1;
bool canReserve=true, canLoad=true, canSave=true, local=true, second=false, g_pbMarked=false;
struct Vals { int* pMatchState=&phase; unsigned* pFrameCount=&counter; bool isFrameFrozen=false; } g_gameVals;
struct SnapshotApparatus {
 static int GetNetSessionKind(){return net;}
 bool ReserveSlots(const char*,int n){assert(n==1);return canReserve;}
 bool save_snapshot_index(int i){assert(!i && play==1);saved=frame;save1=p1;save2=p2;savedCounter=counter;return canSave;}
 bool load_snapshot_index(int i){assert(!i);if(!canLoad)return false; frame=saved;p1=save1;p2=save2;counter=savedCounter;if(corrupt)--p2.currentHP;phase=3;play=0;return true;}
 bool check_if_valid(CharData* a,CharData* b){return a==&p1 && b==&p2;}
};
struct UnlimitedPlaybackManager {
 static UnlimitedPlaybackManager& Instance(){static UnlimitedPlaybackManager a;return a;}
 bool IsReplayRecording(){return false;}
};
namespace BotRuntime {
 constexpr int State_Loading=1,State_Ready=2,State_Failed=4;
 struct Status { int character=0,state=2; uint64_t steamId=15; } status;
 Status GetStatus(int){return status;}
 bool GetSideDriver(){return false;}
 bool Active(int i){assert(i==1);return second;}
 void Use(uint64_t key,int ch){++loads; status={ch,State_Loading,key};}
 void StopBot(int slot){assert(!slot);++stops;status={-1,0,0};}
 void EvalSaveMemory(int i,int j){assert(i==0&&j==1);savedTick=memoryTick;}
 void EvalRestoreMemory(int i,int j){assert(i==0&&j==1);memoryTick=savedTick;++restores;}
 void EvalReset(int,int){++resets;memoryTick=0;}
 int EvalStep(CharData* me,CharData*,bool act){
  assert(me->charIndex==status.character && status.state==State_Ready);
  ++memoryTick;
  if(act){++moves;return invalid?invalid:0x36;}
  ++watches;return -1;
 }
}
namespace BotFarm { bool IsWorker(){return false;} }
namespace BotPipeline { struct Status { bool active=false; } state; Status GetStatus(){return state;} }
namespace BotBuilder { bool Busy(){return false;} }
namespace ReplayPauseHud {
 int PlaybackState(){return play;}
 bool SetPaused(bool p){if(play!=(p?0:1))return false;play=p;return true;}
}
alignas(int) char ram[0x900000]{};
char* g_base=ram;
char* ReplayManager(){return ram;}
int Round(){return roundNum;}
int RoundLength(int r){
 if(r<1||r>5)return -1;
 int n=0;std::memcpy(&n,ram+8+0x488+(r-1)*0xa0,4);return n;
}
int PlaybackFrame(){return frame;}
int PlaybackState(){return play;}
bool InReplayBattle(){return local;}
int g_ignoreBattle=0,g_leanTicks=0,g_tickObserver=0,g_startObserver=0,g_preTick=0,g_budgetMs=0;
constexpr int ADDR_BattleSceneSingleton=0x730000, OFFSET_BattleScene_InputSides=8, BATTLE_INPUT_SIDE_STRIDE=28;
#define LOG(...) ((void)0)
#include "GhostPreview.inl"

#include <sstream>
#include <cmath>
#include <locale>
#include "ReplaySim.h"
using ReplaySim::ReviewStatus;
using ReplaySim::ReviewMarker;
std::string markerFile,reviewKey="674e31775944656a";
int g_desyncRound=0;
bool g_inReplay=true;
bool ReadReviewFile(const std::string& key,std::string& data){
 if(key!=reviewKey)return false;
 data=markerFile;
 return true;
}
#include "ReviewTimeline.inl"
uint64_t expected=0x674e31775944656aull;
const std::string header="BBREVIEW 1 674e31775944656a\r\n";
static void write32(int off,uint32_t n){std::memcpy(ram+8+off,&n,4);}
static uint16_t& at(int round,int side,int f){
 return reinterpret_cast<uint16_t*>(ram+0x8d4)[((round-1)*2+side)*Preview::capacity+f];
}
static void place(int r,int f){
 roundNum=r;frame=f;
 int index=r-1;std::memcpy(ram+0x64edc,&index,sizeof(index));
}
void pump(){Preview::Pump();Timeline::Pump();}
bool seek(int r,int f){
 Timeline::Command c;c.action=Timeline::Command::Seek;c.id=expected;c.round=r;c.frame=f;
 return Timeline::Enqueue(c);
}
bool branch(int n,bool ghost){
 Timeline::Command c;c.action=Timeline::Command::Play;c.id=expected;c.marker=n;c.ghost=ghost;
 return Timeline::Enqueue(c);
}
void cancel(){
 Timeline::Command c;c.action=Timeline::Command::Cancel;assert(Timeline::Enqueue(c));
}
int ctrl=0;
void tick(bool ghost=false,bool ko=false){
 assert(play==0);
 const auto orig=at(roundNum,0,frame),opp=at(roundNum,1,frame);
 Preview::Word w;Preview::Before(w);
 if(ghost){
  const int pattern[]={0x12,0x35,0x28,0xd6};
  assert(at(roundNum,0,frame)==pattern[ctrl++%4]&&w.slot);
 }else assert(at(roundNum,0,frame)==orig&&!w.slot);
 assert(at(roundNum,1,frame)==opp);
 const int oldRound=roundNum,oldFrame=frame;
 ++frame;++counter;--p1.currentHP;++p2.position_x;
 if(frame==850&&roundNum==1&&RoundLength(1)==850)place(2,0);
 if(ko)phase=4;
 Preview::After(w);Timeline::AfterTick();
 assert(at(oldRound,0,oldFrame)==orig&&at(oldRound,1,oldFrame)==opp);
}
void fast(){
 for(int n=0;n<2000&&Timeline::Extra();++n)tick();
 assert(play==0);tick();pump();
}
// Replay data can come from the real two-round .dat. Engine phase, actors, and
// the four test Ghost inputs are doubles, not observations from a running game.
static void arriveAndCompare(int which,int r,int f){
 const auto& s=Timeline::published;
 while(s.seeking){
  assert(play==0&&frame<f&&roundNum==r&&Preview::Index()==r-1);
  fast();
 }
 assert(s.id==expected&&s.available&&!s.failed&&s.paused&&s.round==r&&s.frame==f);
 const auto hp=p1.currentHP,x=p2.position_x;
 const unsigned start=counter;
 for(bool ghost:{false,true}){
  assert(branch(which,ghost));pump();
  assert(s.playing&&s.markerIndex==which&&s.ghost==ghost&&play==0);
  for(int i=1;i<=4;++i){
   tick(ghost);
   assert(s.played==i&&s.playing&&s.round==r&&s.frame==f+i);
   pump();
  }
  assert(!s.playing&&!s.failed&&s.paused&&play==1&&s.round==r&&s.frame==f);
  assert(counter==start&&p1.currentHP==hp&&p2.position_x==x);
  assert(Timeline::Identity()==expected);
 }
 std::printf("PASS: R%d-F%d original and synthetic P1 Ghost, untouched P2, input table and anchor restored\n",r,f);
}

static bool boundaryStep(){
 const auto& s=Timeline::published;
 for(int step=0;step<2;++step){
  if(!step)Timeline::AfterTick();else pump();
  if(play!=0||s.failed||!s.available||!s.seeking||s.paused||s.playing||s.id!=expected){
   std::fprintf(stderr,"FAIL: seeking R2-F606 at %s, phase=%d sceneRound=%d replayIndex=%d frame=%d "
                "paused=%d failed=%d seeking=%d message=%s\n",step?"EndScene":"AfterTick",
                phase,roundNum,Preview::Index(),frame,play==1,s.failed,s.seeking,s.message);
   return false;
  }
  assert(!Timeline::Extra());
 }
 return true;
}
static int roundRegression(){
 assert(RoundLength(1)==3876&&RoundLength(2)==2241);
 expected=Timeline::Identity();reviewKey=Timeline::Key(expected);
 markerFile="BBREVIEW 1 "+reviewKey+"\n1 1569 0 85 123528d6\n1 1742 0 83 123528d6\n2 606 0 99 123528d6\n";
 Preview::installed=true;phase=2;play=0;place(1,0);Timeline::Changed();pump();
 const auto& s=Timeline::published;
 assert(s.markers&&s.markers->size()==3&&s.id==expected);
 assert(seek(1,1569));pump();
 for(int i=0;i<90;++i){++frame;Timeline::AfterTick();pump();assert(play==0&&s.seeking&&!s.failed);}
 phase=3;
 arriveAndCompare(0,1,1569);
 assert(seek(1,1742));pump();arriveAndCompare(1,1,1742);
 assert(seek(2,606));pump();assert(s.seeking&&play==0);
 while(frame<RoundLength(1)-10)tick();
 while(frame<RoundLength(1)){tick(false,frame+1==RoundLength(1));pump();}
 assert(phase==4);
 // Fade-out, result and scene handoff. Simulate BattleScene advancing
 // independently of ReplayRound_Begin, including temporarily missing actors.
 for(int stage:{4,5,6}){
  phase=stage;
  for(int i=0;i<40;++i)if(!boundaryStep())return 10;
 }
 roundNum=2;phase=2;g_interfaces.player1.p=nullptr;
 if(!boundaryStep())return 11; // R2 scene with R1's replay index and final frame
 g_interfaces.player1.p=&p1;
 phase=3;frame=800; // contradictory scene/manager indices even with live actors
 if(!boundaryStep())return 12;
 place(2,3876);
 if(!boundaryStep())return 13; // manager index has advanced, frame has not
 phase=2;place(2,606);
 if(!boundaryStep())return 14; // a non-combat cursor matching the target must not anchor
 place(2,0);
 for(int i=0;i<150;++i){++frame;if(!boundaryStep())return 15;}
 phase=3;arriveAndCompare(2,2,606);
 assert(ctrl==12&&!moves&&!watches);
 std::puts("PASS: simulated fade and round call, delayed index and frame reset, no transition pause.");
 assert(seek(2,808));pump();tick();pump();cancel();pump();
 assert(s.failed&&!s.seeking&&s.paused&&play==1);
 // A real in-fight stall must end seek without leaving the game paused.
 assert(seek(2,808));pump();assert(s.seeking&&!s.paused);
 for(int i=0;i<1200&&s.seeking;++i)pump();
 assert(!s.seeking&&s.failed&&!s.paused&&play==0);
 std::puts("PASS: in-fight cancel pauses; stalled fight times out without pausing.");
 auto restart=[&](){
  phase=3;place(1,1742);play=1;Timeline::Changed();pump();
  assert(seek(2,606));pump();assert(s.seeking&&!s.paused);
  phase=4;frame=RoundLength(1);
  assert(boundaryStep());
 };
 restart();cancel();pump();
 assert(!s.seeking&&s.failed&&!s.paused&&play==0);
 restart();for(int i=0;i<700;++i)assert(boundaryStep());
 for(int i=0;i<3600&&s.seeking;++i)pump();
 assert(!s.seeking&&s.failed&&!s.paused&&play==0);
 std::puts("PASS: transition accepts >600 stationary frames; both cancel and timeout avoid pausing.");
 // Change one input after a valid seek request. Reject the new identity
 // before a branch or even the first extra fast-forward tick can run.
 restart();at(2,1,605)^=1;place(2,130);phase=3;
 assert(!Timeline::Extra());
 Timeline::AfterTick();pump();
 assert(!s.seeking&&s.failed&&!s.paused&&play==0&&!s.playing&&!Preview::busy);
 assert(std::strstr(s.message,"identity")!=nullptr);
 at(2,1,605)^=1;assert(Timeline::Identity()==expected);
 std::puts("PASS: changed P2 input between rounds aborts before any extra tick, branch or pause.");
 return 0;
}
// The recorded P2 input and both input tables must survive unequal A/B branches.
// End each exact-length branch with KO, including the single-tick case.
static int independentLengths(){
 expected=Timeline::Identity();reviewKey=Timeline::Key(expected);
 const auto v2="BBREVIEW 2 "+reviewKey+"\r\n";
 std::string words;
 for(int k=0;k<225;++k)words+="123528d6";
 Timeline::Points rows;
 assert(Timeline::Parse(v2+"1 2976 0 1 "+words+" 900\n",reviewKey,rows));
 assert(rows.size()==1&&rows.front().ghost.size()==900);
 for(const char* malformed:{"1 100 0 33","1 100 0 33 12","1 100 0 33 12 0","1 100 0 33 12 -1",
    "1 100 0 33 12 +1","1 100 0 33 12 901","1 100 0 33 12 1.0","1 100 0 33 12 1x",
    "1 100 0 33 12 314159265358979323846","1 100 0 33 12 1 2","1 100 0 33 11f 2",
    "1 100 0 33 fe 2","1 3875 0 33 12 2","1 3875 0 33 1212 1"})
  assert(!Timeline::Parse(v2+malformed,reviewKey,rows));
 assert(!Timeline::Parse(v2+"1 100 0 33 "+words+"12 1\n",reviewKey,rows));
 assert(!Timeline::Parse("BBREVIEW 3 "+reviewKey+"\n1 100 0 88 12 1\n",reviewKey,rows));
 assert(!Timeline::Parse(v2+std::string(2*1024*1024,'5'),reviewKey,rows));
 std::string large=v2;
 for(int i=0;i<512;++i)large+="1 "+std::to_string(100+i)+" 0 50 "+words+" 1\n";
 assert(large.size()>320*1024&&Timeline::Parse(large,reviewKey,rows)&&rows.size()==512);
 assert(!Timeline::Parse(large+"1 700 0 1 12 1\n",reviewKey,rows));
 const auto v3="BBREVIEW 3 "+reviewKey+"\n";
 for(const char* invalid:{"1 100 0 1 15 1 61 0 0","1 60 0 1 15 1 60 0 0",
       "1 100 0 1 15 1 30 61 0","1 100 0 1 15 1 30 0 -1","1 100 0 1 15 1 30 0 0 1",
       "1 3872 0 1 15 2 60 0 4","1 3872 0 1 15 2 60 3 0"})
  assert(!Timeline::Parse(v3+invalid,reviewKey,rows));
 assert(Timeline::Parse(v3+"1 531 0 30.2 "+words.substr(0,714)+" 47 60 60 60\n",reviewKey,rows));
 assert(rows[0].Start()==471 && rows[0].Frames(true)==477 && rows[0].Frames(false)==167);
 const int lengths[][2]={{900,251},{247,900},{1,1}};
 markerFile=v2;
 for(const auto& pair:lengths)
  markerFile+="1 100 0 85 "+words.substr(0,2*pair[1])+" "+std::to_string(pair[0])+"\r\n";
 Preview::installed=true;place(1,100);Timeline::Changed();pump();
 const auto& s=Timeline::published;
 assert(s.markers&&s.markers->size()==3&&s.id==expected&&s.paused&&Preview::limit==120);
 const int hp=p1.currentHP,loc=p2.position_x;
 for(int n=0;n<3;++n)for(bool ghost:{false,true}){
  ctrl=0;const int want=lengths[n][ghost?1:0];
  assert(branch(n,ghost));pump();
  assert(s.playing&&!s.paused&&Preview::remaining==want);
  for(int i=1;i<=want;++i){
   tick(ghost,i==want);
   assert(s.playing&&s.played==i&&s.frame==100+i&&s.paused==(i==want));
   pump();
  }
  assert(s.paused&&!s.playing&&!s.failed&&s.frame==100&&s.played==want&&phase==3&&Preview::limit==120);
  assert(Timeline::Identity()==expected&&p1.currentHP==hp&&p2.position_x==loc);
 }
 markerFile=v3+"1 160 0 88 "+words+" 47 60 60 60\n";
 Timeline::Changed();pump();
 for(bool ghost:{false,true}){
  for(bool ko:{true,false}){
   ctrl=0;const int core=ghost?900:47;
   assert(branch(0,ghost));pump();
   assert(s.playing && !s.tailEnded && Preview::remaining==120+core);
   const int expectedTicks=60+core+(ko?17:60);
   for(int i=0;i<expectedTicks;++i){
    tick(ghost && i>=60 && i<60+core,ko&&i+1==expectedTicks);
    assert(s.played==i+1 && !s.failed && s.tailEnded==(ko&&i+1==expectedTicks));
    pump();
   }
   assert(!s.playing && !s.failed && s.paused && s.frame==100 && s.played==expectedTicks);
   assert(ctrl==(ghost?core:0)&&Timeline::Identity()==expected&&p1.currentHP==hp&&p2.position_x==loc);
  }
 }
 std::puts("PASS BBREVIEW 3 seek before F531, 60F native prefix and tails, 900F input, KO early tail, identical state after return.");
 assert(branch(0,false));pump();tick(false,true);pump();
 assert(s.paused&&s.failed&&!s.playing&&s.played==1&&s.frame==100&&phase==3);
 assert(!moves&&!watches&&!resets&&!loads&&!restores);
 std::puts("PASS: BBREVIEW 2 strict bounds, original/Ghost 900/251, 247/900 and 1/1, KO restore, early KO refused, manual preview still 120.");
 return 0;
}
int main(int argc, char** argv){
 std::setvbuf(stdout,nullptr,_IONBF,0);
 // Optional externally decoded table. Read from stdin, never persist player data.
 if(argc==2&&(std::strcmp(argv[1],"--simulated-rounds")==0||std::strcmp(argv[1],"--independent-lengths")==0)){
  write32(0x230,0);write32(0x234,1);write32(0x840,2);
  write32(0x488,3876);write32(0x488+0xa0,2241);
  for(int r:{1,2})for(int i=0;i<RoundLength(r);++i){at(r,0,i)=0xab65;at(r,1,i)=0x4432;}
  if(std::strcmp(argv[1],"--independent-lengths")==0)return independentLengths();
  std::puts("Two-round regression with synthetic input tables.");
  return roundRegression();
 }
 if(argc==2){
  const size_t size=0x64ef0;
  if(std::fread(ram,1,size,stdin)!=size)return 2;
  auto key=Timeline::Key(Timeline::Identity());
  if(key!=argv[1])return 3;
  std::printf("PASS: C++ and Python replay ID %s\n",key.c_str());
  return 0;
 }
 Preview::installed=true;
 write32(0x230,0);write32(0x234,1);write32(0x840,2);
 for(int r=1;r<=2;++r){
  write32(0x488+0xa0*(r-1),850);
  for(int i=0;i<850;++i){at(r,0,i)=0xab65;at(r,1,i)=0x4432;}
 }
 assert(Timeline::Identity()==expected);
 Timeline::Points rows;
 const auto key=Timeline::Key(expected);
 markerFile=header+"1 310 0 95.5 123528d6\r\n2 12 1 91\r\n";
 assert(Timeline::Parse(markerFile,key,rows)&&rows.size()==2);
 assert(rows[0].ghost.size()==4&&rows[0].rating==95.5&&rows[1].ghost.empty());
 for(const char* malformed:{"0 20 1 10","1 850 1 75","2 0 2 88","3 1 0 90","1 0 0 nan",
   "2 1 0 101","1 2 0 75 02E","1 1 1 88 00","1 1 0 0 1g","2 849 0 1 2526","2 2 0 41 15 bad"})
  assert(!Timeline::Parse(header+malformed,key,rows));
 assert(!Timeline::Parse(markerFile,"different",rows));
 assert(!Timeline::Parse(header+"1 310 0 90 "+std::string(482,'5'),key,rows));
 assert(Timeline::Parse(header+"1 310 0 90 "+std::string(480,'5'),key,rows));
 Timeline::Changed();pump();
 const auto& s=Timeline::published;
 assert(s.available&&s.paused&&s.id==expected&&s.markers&&s.markers->size()==2);
 // Last tick must be presented, including for a one-frame jump.
 assert(seek(1,101));pump();assert(s.seeking&&!s.paused&&!Timeline::Extra());fast();
 assert(s.paused&&frame==101&&!s.seeking);
 assert(seek(1,310));pump();assert(Timeline::Extra());fast();
 assert(frame==310&&s.paused&&!s.failed);
 assert(seek(1,310));pump();assert(!s.seeking&&s.paused);
 const int hp=p1.currentHP,loc=p2.position_x;
 for(bool ghost:{false,true}){
  assert(branch(0,ghost));pump();
  assert(s.playing&&s.ghost==ghost&&!s.paused&&s.played==0);
  assert(!seek(2,12)&&!branch(0,!ghost));
  for(int i=0;i<4;++i){
   tick(ghost);
   assert(s.playing&&s.played==i+1&&s.frame==311+i&&s.paused==(i==3));
   pump();
  }
  assert(s.paused&&s.frame==310&&!s.playing&&!s.failed&&s.played==4);
  assert(p1.currentHP==hp&&p2.position_x==loc);
  assert(!moves&&!watches&&!resets&&!loads&&!restores);
 }
 assert(branch(0,true));pump();tick(true);pump();cancel();pump();assert(s.paused&&frame==310);
 assert(seek(1,105));pump();assert(s.failed&&s.paused&&frame==310);
 assert(seek(2,12));pump();tick();pump();cancel();pump();
 assert(s.paused&&!s.seeking&&frame==311&&s.failed);
 assert(seek(2,12));pump();
 while(roundNum==1&&frame<840)tick();
 // Actual CanRunExtraTick() stops ten ticks before recorded inputs run out.
 while(roundNum==1){tick();pump();}
 fast();assert(roundNum==2&&frame==12&&s.paused&&!branch(1,false));
 g_gameVals.isFrameFrozen=true;assert(seek(2,50));pump();assert(s.failed&&!s.seeking);
 g_gameVals.isFrameFrozen=false;
 // Changing a replay under an existing selection invalidates all old markers.
 at(2,1,19)^=1;assert(seek(2,50));pump();assert(s.id!=expected&&!s.markers&&!s.seeking);
 at(2,1,19)^=1;Timeline::Changed();pump();assert(s.id==expected);
 assert(seek(2,90));pump();net=1;pump();assert(!s.available&&!s.seeking&&!s.markers);
 net=-1;g_tickObserver=1;pump();assert(!s.available);
 g_tickObserver=0;g_pbMarked=true;pump();assert(!s.available);
 g_pbMarked=false;g_inReplay=false;pump();assert(!s.available);
 std::puts("PASS: replay fingerprint, strict parser, one-frame & cross-round seeks, "
           "original/ghost A/B, final-frame capture, exact restore, refusal and cancellation.");
}
