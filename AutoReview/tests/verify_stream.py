"""Linux integration harness for Studio and the C++ capture controller.
Run python -B tests/verify_stream.py /path/to/mod with g++, FFmpeg and ffprobe.
The replay clocks and D3D are simulated. The process, directories, acknowledgements
and MP4s are real. Nothing here installs the mod or starts the game.
"""
from pathlib import Path
from unittest.mock import patch
import json, subprocess, sys
ROOT=Path(__file__).resolve().parents[1]
MOD=Path(sys.argv[1]).resolve()/'src'
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
import test_capture,test_render,render,install_im
h=test_capture.HARNESS
parse=(MOD/'Game/ReplayAi/ReviewTimeline.inl').read_text()
cpp=h[:h.index('using HANDLE=')]+r'''
#include <filesystem>
#include <algorithm>
#include <chrono>
#include <thread>
#include <fstream>
#include <sstream>
#include <cmath>
namespace fs=std::filesystem;
using HANDLE=FILE*;
struct ULARGE_INTEGER {uint64_t QuadPart;};
enum {GENERIC_WRITE=1,CREATE_NEW,FILE_ATTRIBUTE_NORMAL=4,FILE_ATTRIBUTE_DIRECTORY=8,
      FILE_ATTRIBUTE_REPARSE_POINT=16,INVALID_FILE_ATTRIBUTES=-1,ERROR_ALREADY_EXISTS=23};
constexpr HANDLE INVALID_HANDLE_VALUE=nullptr;
W GamePathW(const wchar_t* p){return W(p);}
fs::path native(W s){std::replace(s.begin(),s.end(),L'\\',L'/');return fs::path(s);}
int GetCurrentProcessId(){return 7;}
uint64_t GetTickCount64(){return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
int GetLastError(){return ERROR_ALREADY_EXISTS;}
bool GetDiskFreeSpaceExW(const wchar_t* p,ULARGE_INTEGER* a,void*,void*){a->QuadPart=fs::space(native(p)).available;return true;}
bool CreateDirectoryW(const wchar_t* p,void*){return fs::create_directory(native(p));}
int GetFileAttributesW(const wchar_t* p){
 auto f=native(p);if(!fs::exists(f))return INVALID_FILE_ATTRIBUTES;
 return fs::is_directory(f)?FILE_ATTRIBUTE_DIRECTORY:FILE_ATTRIBUTE_NORMAL;
}
HANDLE CreateFileW(const wchar_t* p,int,int,void*,int,int,void*){return fopen(native(p).c_str(),"wbx");}
bool WriteFile(HANDLE f,const void* p,DWORD n,DWORD* written,void*){*written=fwrite(p,1,n,f);return n==*written;}
bool CloseHandle(HANDLE h){return !fclose(h);}
bool MoveFileW(const wchar_t* a,const wchar_t* b){fs::rename(native(a),native(b));return true;}
DWORD GetEnvironmentVariableW(const wchar_t* p,wchar_t* buf,DWORD size){
 auto key=W(p);auto v=getenv(std::string(key.begin(),key.end()).c_str());if(!v)return 0;
 std::string s(v);if(size<=s.size())return s.size()+1;
 std::wcscpy(buf,W(s.begin(),s.end()).c_str());return s.size();
}
'''+h[h.index('#pragma pack'):h.index('#include "Game/ReplayAi/ReviewCapture.inl"')]+r'''
#define _WIN32
#include "Game/ReplayAi/ReviewCapture.inl"
#undef _WIN32
namespace BotFarm {bool IsWorker(){return false;}}
namespace BotBuilder {
 bool Busy(){return false;}
 bool CanStartHere(std::string&){return true;}
 bool WatchReplay(const W& path,std::string&){return fs::exists(native(path));}
}
#include "Game/ReplayAi/ReviewMovie.inl"
using Points=std::vector<ReviewMarker>;
int RoundLength(int){return 14400;}
bool InRange(int r,int f){return r>=1 && r<=5 && f<14400;}
'''+parse[parse.index('int Digit('):parse.index('void Load(')]+r'''
int main(){
 std::ofstream log("launch.log",std::ios::app);log<<"launch"<<std::endl;
 std::string token=getenv("BBCF_IM_REVIEW_VIDEO");
 std::string base="BBCF_IM/ReplayAI/AutoReview/",job="job-"+token.substr(32);
 std::ifstream in(base+job+".txt");
 std::string raw((std::istreambuf_iterator<char>(in)),{});
 auto rows=std::make_shared<Points>();assert(Parse(raw,token.substr(0,16),*rows));
 state.markers=rows;state.round=1;state.frame=1;state.available=true;state.paused=true;
 state.id=std::stoull(token.substr(0,16),nullptr,16);
 auto deadline=GetTickCount64()+90000;
 while(GetTickCount64()<deadline){
   if(state.seeking){state.round=state.targetRound;state.frame=state.targetFrame;state.paused=true;state.seeking=false;}
   else if(state.playing){
     auto m=rows->at(state.markerIndex);
     if(state.tailEnded){state.playing=false;state.paused=true;state.frame=m.Start();}
     else{++state.played;++state.frame;state.tailEnded=state.played==m.lead+m.Core(state.ghost)+(state.ghost?2:1);}
   }
   ReviewCapture::OnFrame(&device);ReviewMovie::OnFrame();
   if(fs::exists(base+token.substr(32)+".video")){
     log<<"plays="<<plays.size()<<" seeks="<<seeks.size()<<" success="<<ReviewCapture::Succeeded()<<std::endl;
     break;
   }
   if(ReviewCapture::Busy() && state.paused)std::this_thread::sleep_for(std::chrono::milliseconds(2));
 }
 return ReviewCapture::Succeeded()?0:1;
}
'''
t=test_render.Render()
t.setUp()
try:
    (t.root/'Core').mkdir()
    (t.root/'Core/utils.h').touch()
    (t.root/'Windows.h').touch()
    (t.root/'bridge.cpp').write_text(cpp)
    subprocess.run(['g++','-std=c++17','-I',t.root,'-I',MOD,t.root/'bridge.cpp','-o',t.exe],check=True)
    (t.game/'BBCF_AutoReview.install.json').touch()
    points=[]
    for r,f,d in [(2, 1482, 6), (2, 1488, 0), (1, 1569, 2), (2, 1430, 0), (2, 354, 0), (2, 288, 0), (1, 1593, 0), (2, 1323, 0), (2, 1340, 0), (2, 1401, 0), (2, 468, 0), (2, 496, 0), (2, 1208, 0), (2, 543, 0), (2, 530, 0), (2, 329, 0), (2, 1011, 0), (1, 1608, 0), (2, 1307, 0), (2, 639, 0), (1, 1224, 0), (1, 1067, 0), (1, 3047, 0), (1, 2013, 0), (1, 1787, 0), (2, 1405, 0), (2, 320, 0), (1, 932, 0), (2, 555, 0), (2, 1378, 0), (1, 527, 10), (1, 531, 0), (2, 874, 0), (2, 201, 0), (1, 1719, 0)]:
        run=dict(t.report['points'][0]['runs'][0],first=d,length=d+2,original_length=d+1,inputs=[[5,5,3]]*d+[[5,21,3],[5,85,3]])
        points.append(dict(id=f'R{r}-F{f}',round=r,frame=f,score=70,representative=0,runs=[run]))
    t.report.update(points=points)
    t.report_path.write_text(json.dumps(t.report))
    ids=[p['id'] for p in points]
    with patch.object(install_im,'game_exe',return_value=t.exe):
        def go():return render.run(t.game,t.out,t.report,t.cache_name,ids=ids,context=True,timeout=30)
        videos=go()
        assert len(videos)==35 and videos==go()
    assert videos==render.completed(t.out,t.report)
    root=t.review/'Captures'/('job-'+t.nonce)
    log=(t.game/'launch.log').read_text()
    print(log)
    assert log.count('launch')==1 and 'plays=70 seeks=34 success=1' in log
    assert t.done.read_bytes()==b'OK\n'
    assert sorted(p.name for p in root.glob('.ok-*'))==sorted('.ok-'+k for k in ids)
    assert not list(root.rglob('*.bmp'))
    print('PASS real C++ ReviewMovie + ReviewCapture + Timeline::Parse -> render.py + FFmpeg -> .ok -> OK. 1 subprocess launch, 35 verified MP4, 35 ACK, 0 BMP, resume without restart. Linux simulated D3D/replay ticks.')
finally:
    t.doCleanups()
