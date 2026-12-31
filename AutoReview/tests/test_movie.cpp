// g++ -std=c++14 -Wall -Wextra -Werror -I mod/src/Game/ReplayAi tests/test_movie.cpp
#include <cassert>
#include <string>
#include <cstdint>
#include <vector>
#include <algorithm>
#include <iostream>
#include <memory>
#include "ReplaySim.h"
using namespace std;
uint64_t now=0;
uint64_t GetTickCount64(){return now;}
wstring key=L"818f0a967dd3adcd" L"1111111111111111" L"abcdefabcdefabcd";
const unsigned INVALID_FILE_ATTRIBUTES=~0u;
unsigned GetFileAttributesW(const wchar_t*){return INVALID_FILE_ATTRIBUTES;}
wstring GamePathW(const wstring& name){return name;}
bool streaming=false,store=true;
unsigned GetEnvironmentVariableW(const wchar_t* name,wchar_t* dst,int n){
    if(wstring(name)==L"BBCF_IM_REVIEW_VIDEO"){key.copy(dst,n); return (unsigned)key.size();}
    if((wstring(name)==L"BBCF_IM_REVIEW_STREAM" && streaming) ||
       (wstring(name)==L"BBCF_IM_REVIEW_STORE" && store)){dst[0]=L'1';return 1;}
    return 0;
}
namespace BotFarm{bool worker=false;bool IsWorker(){return worker;}}
namespace BotBuilder {
    bool ready=true;wstring file;
    bool Busy(){return false;}
    bool CanStartHere(string&){return ready;}
    bool WatchReplay(const wstring& f,string&){file=f;return true;}
}
ReplaySim::ReviewStatus status;
ReplaySim::ReviewStatus ReplaySim::GetReviewStatus(){return status;}
namespace ReviewCapture {
    string result;uint64_t id=0;bool active=false,ok=true;
    bool Write(const wstring& path,const char* src,size_t len){
        assert(path==L"BBCF_IM\\ReplayAI\\AutoReview\\abcdefabcdefabcd.video");
        result.assign(src,len);return true;
    }
    void RequestBatch(uint64_t k,bool stream){assert(stream==(streaming && store));active=true;id=k;}
    void Cancel(){active=false;}
    bool Busy(){return active;}
    bool Succeeded(){return ok;}
    const char* Message(){return "stopped";}
}
#include "ReviewMovie.inl"
int main(){
    using namespace ReviewMovie;
    using namespace ReviewCapture;
    for(int m=0;m<9;++m) {
        streaming=m>=7;store=m!=8;
        Session s;now=50;BotFarm::worker=(m==1);result.clear();active=false;
        BotBuilder::file.clear();status={};
        key[2]=m==0?'X':'8';
        s.Init();
        for(int j=0;j<119;++j)s.Step();
        assert(BotBuilder::file.empty());
        s.Step();
        if(m<2){assert(s.state==State::Off && BotBuilder::file.empty());continue;}
        assert(BotBuilder::file==L"BBCF_IM\\ReplayAI\\Cache\\L1111111111111111.dat");
        if(m==2){now+=120001;s.Step();assert(result=="ERROR timeout\n");continue;}
        status.available=true;status.id=(m==3?9:0x818f0a967dd3adcdull);
        status.markers=make_shared<vector<ReplaySim::ReviewMarker>>(1);
        s.Step();
        if(m==3){assert(result.find("ERROR")==0 && !active);continue;}
        assert(active && id==status.id);
        if(m==4 || m==8){now+=540001;s.Step();assert(!active && result=="ERROR timeout\n");continue;}
        if(m==7)now+=2700000;
        s.Step();assert(result.empty());
        ok=m>=6;active=false;s.Step();
        assert(result==(ok?"OK\n":"ERROR stopped\n"));
        result.clear();s.Step();assert(result.empty());
    }
    cout<<"PASS: visible game handoff, startup gates, exact replay ID, single receipt, failure, legacy timeout and long managed session.\n";
}
