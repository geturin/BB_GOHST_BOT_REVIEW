"""Run ReviewCapture.inl and ReviewMovie.inl under Linux with synthetic replay, D3D9 and file APIs.
Usage: python tests/test_capture.py /path/to/patched/mod
No game, rendering or live snapshots. All writes are captured in memory.
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

HARNESS = r'''
#include "Game/ReplayAi/ReplaySim.h"
#include <cassert>
#include <cwchar>
#include <cstring>
#include <cstdio>
#include <map>
#include <utility>

using namespace ReplaySim;
ReviewStatus state;
std::vector<std::pair<int,bool>> plays;
std::vector<int> seeks;
int numCancels=0;
ReviewStatus ReplaySim::GetReviewStatus() {return state;}
bool ReplaySim::ReviewPlay(uint64_t id,int index,bool ghost) {
    const auto& m=state.markers->at(index);
    assert(state.id==id && state.paused && !state.playing && !state.seeking);
    assert(state.round==m.round && state.frame==m.Start() && !state.failed);
    plays.emplace_back(index,ghost);
    state.markerIndex=index;state.playing=true;state.paused=false;state.ghost=ghost;
    state.tailEnded=false;state.played=0;
    return true;
}
void ReplaySim::ReviewCancel(){++numCancels;}
bool ReplaySim::ReviewSeek(uint64_t id,int round,int frame){
    assert(state.id==id && !state.playing && !state.seeking);
    seeks.push_back(frame);state.targetRound=round;state.targetFrame=frame;
    state.seeking=true;state.paused=false;return true;
}

// Simulate only platform APIs. Keep Prepare, Save, Publish and the state machine intact.
#define swprintf_s(buf,...) std::swprintf(buf,sizeof(buf)/sizeof(wchar_t),__VA_ARGS__)
#define sprintf_s(buf,...) std::snprintf(buf,sizeof(buf),__VA_ARGS__)
using W=std::wstring;
using DWORD=uint32_t;
using LONG=int32_t;
using HANDLE=std::string*;
struct ULARGE_INTEGER {uint64_t QuadPart;};
enum {GENERIC_WRITE=1,CREATE_NEW,FILE_ATTRIBUTE_NORMAL=4,FILE_ATTRIBUTE_DIRECTORY=8,
      FILE_ATTRIBUTE_REPARSE_POINT=16,INVALID_FILE_ATTRIBUTES=-1,ERROR_ALREADY_EXISTS=23};
constexpr HANDLE INVALID_HANDLE_VALUE=nullptr;
std::map<W,std::string> files;
std::map<W,int> signals;
std::vector<W> writes,published;
bool failMove=false,failWrite=false;
W GamePathW(const wchar_t* p){return W(p);}
int GetCurrentProcessId(){return 7;}
uint64_t nowMs=0;
uint64_t GetTickCount64(){return nowMs;}
int GetLastError(){return ERROR_ALREADY_EXISTS;}
uint64_t freeBytes=1ull<<40;
bool GetDiskFreeSpaceExW(const wchar_t*,ULARGE_INTEGER* a,void*,void*){a->QuadPart=freeBytes;return true;}
bool CreateDirectoryW(const wchar_t* p,void*){return files.emplace(p,"").second;}
int GetFileAttributesW(const wchar_t* p){
    const auto it=signals.find(p);
    if(it!=signals.end())return it->second;
    return files.count(p)?FILE_ATTRIBUTE_DIRECTORY:INVALID_FILE_ATTRIBUTES;
}
HANDLE CreateFileW(const wchar_t* path,int,int,void*,int mode,int,void*){
    assert(mode==CREATE_NEW);
    auto added=files.emplace(path,"");
    if(!added.second)return INVALID_HANDLE_VALUE;
    writes.push_back(path);return &added.first->second;
}
bool WriteFile(HANDLE file,const void* p,DWORD n,DWORD* wrote,void*){
    if(failWrite)return false;
    file->assign(static_cast<const char*>(p),n);*wrote=n;return true;
}
bool CloseHandle(HANDLE){return true;}
bool MoveFileW(const wchar_t* src,const wchar_t* dst){
    assert(state.paused && !state.failed && !state.playing && state.ghost);
    assert(writes.back()==W(src)+L"\\pair.txt" && !files.count(dst));
    if(failMove)return false;
    published.emplace_back(dst);files[dst]="published";return true;
}

#pragma pack(push,1)
struct BITMAPFILEHEADER {uint16_t bfType;DWORD bfSize,reserved,bfOffBits;};
struct BITMAPINFOHEADER {DWORD biSize;LONG biWidth,biHeight;uint16_t biPlanes,biBitCount;
    DWORD compression,biSizeImage,pad[4];};
#pragma pack(pop)
enum {FALSE=0,D3DMULTISAMPLE_NONE=0,D3DFMT_A8R8G8B8=21,D3DFMT_X8R8G8B8,
      D3DTEXF_NONE,D3DPOOL_SYSTEMMEM,D3DLOCK_READONLY};
bool FAILED(int hr){return hr<0;}
struct D3DSURFACE_DESC {unsigned Width=4,Height=4;int Format=D3DFMT_X8R8G8B8,MultiSampleType=0;};
struct D3DLOCKED_RECT {void* pBits;int Pitch;};
struct IDirect3DSurface9 {
    unsigned char data[80];  // 4 x 4 BGRA, with a four-byte gap between rows
    int GetDesc(D3DSURFACE_DESC* d){*d={};return 0;}
    void Release(){}
    int LockRect(D3DLOCKED_RECT* l,void*,int){
        std::memset(data,(state.ghost?10:0)+state.played,sizeof(data));
        *l={data,20};return 0;
    }
    int UnlockRect(){return 0;}
};
struct IDirect3DDevice9 {
    IDirect3DSurface9 surface;
    int GetRenderTarget(int,IDirect3DSurface9** out){*out=&surface;return 0;}
    int CreateOffscreenPlainSurface(unsigned,unsigned,int,int,IDirect3DSurface9** out,void*){
        *out=&surface;return 0;
    }
    int CreateRenderTarget(...){return -1;}
    int StretchRect(...){return -1;}
    int GetRenderTargetData(...){return 0;}
} device;

#include "Game/ReplayAi/ReviewCapture.inl"
// Drive the actual Studio movie entry point. Only the environment and
// interaction with the game's menu are faked.
std::map<W,W> environment;
DWORD GetEnvironmentVariableW(const wchar_t* key,wchar_t* buf,DWORD size){
    const auto it=environment.find(key);
    if(it==environment.end())return 0;
    if(it->second.size()>=size)return DWORD(it->second.size()+1);
    std::wcscpy(buf,it->second.c_str());return DWORD(it->second.size());
}
namespace BotFarm {bool IsWorker(){return false;}}
namespace BotBuilder {
    bool Busy(){return false;}
    bool CanStartHere(std::string&){return true;}
    bool WatchReplay(const W& path,std::string&){
        assert(path==L"BBCF_IM\\ReplayAI\\Cache\\L1111111111111111.dat");return true;
    }
}
#include "Game/ReplayAi/ReviewMovie.inl"
using namespace ReviewCapture;
void pump(){OnFrame(&device);}
void reset(){
    assert(!Busy());files.clear();writes.clear();published.clear();plays.clear();seeks.clear();
    nowMs=0;signals.clear();
    freeBytes=1ull<<40;numCancels=0;failMove=failWrite=false;state={};state.id=0x123456789abcdefULL;
    state.available=state.paused=true;state.round=2;state.frame=624;
    state.markers=std::make_shared<std::vector<ReviewMarker>>(
        std::initializer_list<ReviewMarker>{{2,624,1,80,{0x15,0x55,0x05}}});
}
void start(){
    reset();Request(state.id,0);assert(Busy());pump();assert(plays.size()==1 && !state.ghost);
    Request(3,1);pump();assert(writes.empty()); // Busy request and zero-tick render.
}
void tick(int n){
    state.played=n;state.frame=state.markers->at(state.markerIndex).Start()+n;pump();
}
void full(){
    for(int i=1;i<=3;++i){tick(i);pump();} // Repeated presentation must not duplicate frames.
    assert(Busy() && state.playing);
}
void restore(int delta=0){
    state.playing=false;state.paused=true;
    state.frame=state.markers->at(state.markerIndex).Start()+delta;pump();
}
void original(){
    full();assert(writes.size()==3 && published.empty());restore();
    assert(plays.size()==2 && state.playing && state.ghost && published.empty());
}
void stopped(){assert(!Busy() && published.empty() && numCancels==1);}
void batch(){
    reset();
    // Earlier high score, two lower scores, and an empty sequence must all be skipped.
    state.markers=std::make_shared<std::vector<ReviewMarker>>(
        std::initializer_list<ReviewMarker>{
            {2,610,0,100,{5,5,5}}, {2,670,0,50,{5,5,5}}, {2,700,0,90,{5,5,5}},
            {2,744,0,10,{5,5,5}}, {2,900,1,70,{5,5,5}}, {3,101,1,95,{5,5,5}}, {3,444,1,99,{}}
        });
    RequestBatch(state.id);pump();assert(state.seeking && plays.empty());
}
void arrive(int index){
    auto m=state.markers->at(index);
    assert(state.seeking && state.targetRound==m.round && state.targetFrame==m.frame);
    pump();assert(Busy() && !state.playing);
    state.round=m.round;state.frame=m.frame;state.seeking=false;state.paused=true;pump();
    assert(state.playing && !state.ghost && state.markerIndex==index);
}
void pairAt(int index){
    size_t before=published.size();arrive(index);
    full();restore();assert(state.playing && state.ghost && state.markerIndex==index);
    full();assert(published.size()==before);restore();assert(published.size()==before+1);
}
void scored(int original,int ghost){
    state.markers=std::make_shared<std::vector<ReviewMarker>>(
        std::initializer_list<ReviewMarker>{{2,624,1,80,std::vector<uint8_t>(ghost,0x55),original}});
}
void independentPair(int original,int ghost){
    const auto need=1ull*(original+ghost)*(1280*720*4+4096)+134217728;
    reset();scored(original,ghost);freeBytes=need-1;
    Request(state.id,0);pump();assert(!Busy() && plays.empty() && writes.empty() && !Succeeded());
    reset();scored(original,ghost);freeBytes=need;
    Request(state.id,0);pump();
    for(bool b:{false,true}){
        assert(Busy() && state.playing && state.ghost==b);
        int duration=b?ghost:original;
        size_t offset=writes.size();
        for(int i=0;i<duration;++i){
            tick(i+1);pump();
            assert(writes.size()==offset+i+1 && published.empty());
            wchar_t path[40];swprintf_s(path,L"\\%ls\\%04d.bmp",b?L"ghost":L"original",i);
            assert(writes.back().substr(writes.back().size()-W(path).size())==path);
        }
        restore();
    }
    assert(Succeeded() && !Busy() && plays.size()==2 && published.size()==1 && !numCancels);
    assert(writes.size()==size_t(original+ghost+1));
    assert(files.at(writes.back())=="BBPAIR 2 0123456789abcdef\n2 624 2 "+std::to_string(ghost)+" "+
           std::to_string(original)+"\n"+std::string(ghost*2,'5')+"\n");
}
void contextPair(){
    reset();state.round=1;state.frame=450;
    state.markers=std::make_shared<std::vector<ReviewMarker>>(
        std::initializer_list<ReviewMarker>{{1,531,0,30.2,std::vector<uint8_t>(357,0x55),47,60,60,60,true}});
    RequestBatch(state.id);pump();assert(state.seeking && state.targetFrame==471);
    state.frame=471;state.paused=true;state.seeking=false;pump();
    for(int i=1;i<=167;++i)tick(i);
    restore();assert(state.playing && state.ghost);
    for(int i=1;i<=440;++i){state.tailEnded=i==440;tick(i);}
    restore();
    assert(Succeeded() && writes.size()==167+440+1 && published.size()==1);
    assert(files.at(writes.back())=="BBPAIR 3 0123456789abcdef\n1 531 1 357 47 60 60 23\n"+std::string(714,'5')+"\n");
    assert(published.front().find(L"R1-F531")!=W::npos);
    std::puts("PASS BBPAIR 3: 60F lead, independent 47/357F decisions, 60/23F real tails, original marker name.");
}

namespace StreamTest {
constexpr int total=35;
const W root=L"BBCF_IM\\ReplayAI\\AutoReview\\Captures\\0123456789abcdef\\";
const W receipt=L"BBCF_IM\\ReplayAI\\AutoReview\\2222222222222222.video";

void launch(ReviewMovie::Session& session,W stream,W store){
    environment.clear();
    environment[L"BBCF_IM_REVIEW_VIDEO"]=L"0123456789abcdef11111111111111112222222222222222";
    if(!stream.empty())environment[L"BBCF_IM_REVIEW_STREAM"]=stream;
    if(!store.empty())environment[L"BBCF_IM_REVIEW_STORE"]=store;
    session.Init();
    for(int i=0;i<120;++i)session.Step();
    assert(!Busy() && !files.count(receipt));
    session.Step();assert(Busy());
}

// Reversed input/rating order. First two anchors share a start. The third
// starts before the fourth, despite a later marker frame. Repeat in round 2.
ReviewMarker row(int k){
    const int i=k%18,r=1+k/18;
    const int start=i<=1?529:i==2?535:i==3?537:550+10*i;
    const int lead=i==0?2:i==1?4:i==2?7:1;
    return {r,start+lead,0,double(k),{0x15,0x55,0x05},2,lead,1,2,true};
}
W id(int k){
    const auto m=row(k);
    return L"R"+std::to_wstring(m.round)+L"-F"+std::to_wstring(m.frame);
}
W ack(int k){return root+L".ok-"+id(k);}
void setup(){
    reset();state.round=1;state.frame=450;
    nowMs=(1ull<<32)-1024; // exercise the 64-bit clock across a DWORD wrap
    auto markers=std::make_shared<std::vector<ReviewMarker>>();
    for(int k=total-1;k>=0;--k)markers->push_back(row(k));
    state.markers=markers;
    // Enough for one largest pair, far less than the sum for the entire job.
    freeBytes=22ull*(1280*720*4+4096)+134217728;
}
void begin(){
    setup();
    RequestBatch(state.id,true);pump();
    assert(Busy() && state.seeking && plays.empty() && published.empty());
}
void pair(int k){
    const auto m=row(k);
    const int index=total-1-k;
    assert(Busy() && !Succeeded() && published.size()==size_t(k));
    if(k%18==1){
        // Same anchor as its predecessor. An unnecessary backward seek would
        // fail in the real replay controller.
        assert(!state.seeking && state.round==m.round && state.frame==m.Start());
    }else{
        assert(state.seeking && state.targetRound==m.round && state.targetFrame==m.Start());
        pump();assert(state.seeking && !state.playing);
        state.round=m.round;state.frame=m.Start();state.seeking=false;state.paused=true;
    }
    if(!state.playing)pump();
    const auto before=writes.size();
    for(bool b:{false,true}){
        assert(state.playing && state.ghost==b && state.markerIndex==index);
        for(int i=1;i<=m.Frames(b);++i){tick(i);pump();}
        assert(published.size()==size_t(k));
        restore();
    }
    assert(Busy() && !Succeeded() && published.size()==size_t(k+1) && published.back()==root+id(k));
    assert(plays.size()==size_t(2*k+2) && writes.size()==before+m.Frames(false)+m.Frames(true)+1);
    assert(files.at(writes.back())=="BBPAIR 3 0123456789abcdef\n"+std::to_string(m.round)+" "+
           std::to_string(m.frame)+" 1 3 2 "+std::to_string(m.lead)+" 1 2\n155505\n");
    assert(state.paused && !state.playing && !state.seeking && state.frame==m.Start());
}
void waitAck(int k){
    const auto seekCount=seeks.size(),written=writes.size();
    RequestBatch(state.id);Request(state.id,0); // busy requests cannot clear stream mode
    for(int i=0;i<200;++i)pump(); // the normal 150-presentation stall guard must not fire
    nowMs+=539999;pump();
    assert(Busy() && !Succeeded() && !numCancels && plays.size()==size_t(2*k+2));
    assert(seeks.size()==seekCount && writes.size()==written && published.size()==size_t(k+1));
    assert(state.paused && !state.playing && !state.seeking && state.markerIndex==total-1-k);
    assert(state.round==row(k).round && state.frame==row(k).Start());
}
void encoded(int k){
    // The encoder has already released the pair when it signals completion.
    files.erase(root+id(k));
    signals[ack(k)]=FILE_ATTRIBUTE_NORMAL;
    pump();
}
void all(){
    setup();ReviewMovie::Session session;launch(session,L"1",L"1");pump();
    for(int k=0;k<total;++k){
        nowMs+=539999;session.Step(); // per-capture and per-encoder clocks are independent
        pair(k);
        if(!k){
            signals[ack(18)]=FILE_ATTRIBUTE_NORMAL; // same frame, wrong round
            signals[ack(1)]=FILE_ATTRIBUTE_NORMAL;  // same start, wrong point
        }
        waitAck(k);session.Step();
        assert(!files.count(receipt));
        if(!k)signals.clear();
        encoded(k); // retain preceding acknowledgements to catch stale matches
        session.Step();
        assert(files.count(receipt)==size_t(k==total-1));
    }
    assert(!Busy() && Succeeded() && !numCancels && published.size()==total);
    assert(plays.size()==2*total && seeks.size()==total-2);
    assert(files.at(receipt)=="OK\n");
    std::puts("PASS stream: 35 ordered pairs, equal starts, two rounds, per-pair space and 539999 ms wait including last.");
}
void modes(){
    for(W stream:{L"",L"0",L"1",L"11"})for(W store:{L"",L"0",L"1",L"11"}){
        if(stream==L"1" && store==L"1")continue;
        reset();ReviewMovie::Session session;
        launch(session,stream,store);pump();pump();
        original();full();restore();session.Step();
        assert(!Busy() && Succeeded() && files.at(receipt)=="OK\n");
    }
    // A stream may not silently omit selected points behind the current cursor.
    setup();state.frame=530;RequestBatch(state.id,true);pump();
    assert(!Busy() && !Succeeded() && seeks.empty() && plays.empty());
    for(const W& stale:{ack(0),root+L".stop"}){
        begin();signals[stale]=FILE_ATTRIBUTE_NORMAL;
        state.frame=state.targetFrame;state.seeking=false;state.paused=true;pump();
        assert(!Busy() && !Succeeded() && plays.empty() && writes.empty());
    }
    setup();ReviewMovie::Session session;launch(session,L"1",L"1");pump();
    nowMs+=540001;pump();session.Step();
    assert(!Busy() && !Succeeded() && numCancels==1 && published.empty());
    assert(files.at(receipt).find("ERROR ")==0);
    std::puts("PASS Studio movie: both flags required, legacy completes without ack, reject stale files and missed windows, point timeout.");
}
void failures(){
    enum Fault { Stop, StopAndAck, CancelRequest, ReplayId, Lost, Failed, Position, Unpaused,
                 NoMarkers, ChangedMarker, Timeout, Directory, Reparse, NoSpace };
    for(Fault fault:{Stop,StopAndAck,CancelRequest,ReplayId,Lost,Failed,Position,Unpaused,
                     NoMarkers,ChangedMarker,Timeout,Directory,Reparse,NoSpace}){
        begin();pair(0);encoded(0);pair(1);
        const auto written=writes.size();
        switch(fault){
        case Stop:signals[root+L".stop"]=FILE_ATTRIBUTE_NORMAL;break;
        case StopAndAck:signals[root+L".stop"]=signals[ack(1)]=FILE_ATTRIBUTE_NORMAL;break;
        case CancelRequest:Cancel();break;
        case ReplayId:++state.id;break;
        case Lost:state.available=false;break;
        case Failed:state.failed=true;break;
        case Position:++state.frame;break;
        case Unpaused:state.paused=false;break;
        case NoMarkers:state.markers.reset();break;
        case ChangedMarker:{
            auto rows=std::make_shared<std::vector<ReviewMarker>>(*state.markers);
            rows->at(state.markerIndex).ghost[0]=5;state.markers=rows;break;
        }
        case Timeout:nowMs+=540001;break;
        case Directory:signals[ack(1)]=FILE_ATTRIBUTE_DIRECTORY;break;
        case Reparse:signals[ack(1)]=FILE_ATTRIBUTE_REPARSE_POINT;break;
        case NoSpace:
            freeBytes=0;encoded(1);
            assert(state.seeking && state.targetFrame==row(2).Start());
            state.frame=state.targetFrame;state.seeking=false;state.paused=true;
            break;
        }
        pump();
        if((fault==Directory || fault==Reparse) && Busy()){
            assert(state.paused && !state.seeking && !state.playing);
            Cancel();pump();
        }
        assert(!Busy() && !Succeeded() && plays.size()==4 && published.size()==2);
        assert(writes.size()==written && seeks.size()==size_t(fault==NoSpace?2:1));
    }
    std::puts("PASS stream: stop wins over ack, cancellation, lost replay/pause, timeout, wrong file type and disk exhaustion.");
}
} // namespace StreamTest

int main(){
    StreamTest::all();
    StreamTest::modes();
    StreamTest::failures();
    // Legacy manual and top-three requests must reset stream mode on reuse.
    contextPair();
    start();original();full();assert(writes.size()==6 && published.empty());restore();
    assert(!Busy() && !numCancels && writes.size()==7 && published.size()==1);
    assert(published.front()==L"BBCF_IM\\ReplayAI\\AutoReview\\Captures\\0123456789abcdef\\R2-F624");
    for(int i=0;i<6;++i){
        W suffix=(i<3?L"\\original\\000":L"\\ghost\\000")+std::to_wstring(i%3)+L".bmp";
        auto& data=files.at(writes[i]);
        assert(writes[i].substr(writes[i].size()-suffix.size())==suffix);
        assert(data.size()==54+64 && data.substr(0,2)=="BM");
        assert(data.substr(54)==std::string(64,char((i<3?0:10)+i%3+1)));
    }
    assert(files.at(writes.back())=="BBPAIR 1 0123456789abcdef\n2 624 2 3\n155505\n");
    Request(state.id,0);pump();assert(!Busy() && published.size()==1 && plays.size()==2);
    start();tick(2);stopped();assert(writes.empty());                   // skipped first tick
    start();original();tick(1);tick(3);stopped();                       // missing Ghost frame
    start();tick(1);restore();stopped();                                // interrupted, e.g. early KO
    start();full();restore(1);stopped();assert(plays.size()==1);         // wrong first return
    start();original();full();restore(-1);stopped();assert(writes.size()==6);
    start();original();full();state.failed=true;restore();stopped();
    start();original();tick(1);++state.id;pump();stopped();
    start();original();tick(1);failWrite=true;tick(2);stopped();
    start();original();full();failMove=true;restore();stopped();
    start();for(int i=0;i<180;++i)pump();stopped();                     // no progress
    batch();pairAt(2);pairAt(4);pairAt(5);
    assert(!Busy() && plays.size()==6 && !numCancels && writes.size()==21);
    assert((seeks==std::vector<int>{700,900,101}));
    assert(files.at(writes[6])=="BBPAIR 1 0123456789abcdef\n2 700 1 3\n050505\n");
    assert(files.at(writes[20])=="BBPAIR 1 0123456789abcdef\n3 101 2 3\n050505\n");
    batch();Cancel();pump();stopped();assert(plays.empty());
    batch();pairAt(2);arrive(4);tick(1);Cancel();pump();
    assert(!Busy() && numCancels==1 && published.size()==1 && seeks.size()==2);
    start();original();full();Cancel();pump();stopped();assert(writes.size()==6);
    reset();RequestBatch(state.id);pump();pump();assert(plays.size()==1 && seeks.empty());
    Cancel();pump();stopped();
    reset();state.paused=false;RequestBatch(state.id);pump();
    assert(!Busy() && !numCancels && plays.empty() && seeks.empty());
    independentPair(900,251);independentPair(247,900);independentPair(1,1);independentPair(900,900);
    for(const auto& bad:std::vector<std::pair<int,int>>{{-1,1},{901,1},{1,901},{1,0},{0,241}}){
        reset();scored(bad.first,bad.second);Request(state.id,0);pump();
        assert(!Busy() && plays.empty() && writes.empty() && !Succeeded());
    }
    reset();scored(900,251);Request(state.id,0);pump();tick(1);scored(899,251);pump();stopped();
    reset();scored(900,251);Request(state.id,0);pump();tick(1);restore();stopped();
    reset();scored(1,900);Request(state.id,0);pump();tick(1);restore();tick(1);restore();stopped();
    reset();scored(1,900);Request(state.id,0);pump();tick(1);tick(2);stopped();
    std::puts("PASS: BBPAIR 1 byte compatibility, BBPAIR 2 exact counts, combined disk bound, unequal/equal, changed marker and premature restore.");
    std::puts("PASS: ReviewCapture.inl, both restores before publication, top 3 in chronological order, cancellation and failures.");
}
'''


def check(src):
    with tempfile.TemporaryDirectory(prefix="verify-capture-") as td:
        path = Path(td)
        (path / 'Core').mkdir()
        (path / 'Core/utils.h').touch()
        (path / 'capture.cpp').write_text(HARNESS, encoding='utf-8')
        exe = path / 'capture'
        subprocess.run([os.environ.get('CXX', 'g++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-I', str(path), '-I', str(src.resolve() / 'src'), str(path / 'capture.cpp'),
                        '-o', str(exe)], check=True)
        subprocess.run([str(exe)], cwd=path, check=True, timeout=15)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('src', type=Path, help='patched mod source root')
    check(parser.parse_args().src)
