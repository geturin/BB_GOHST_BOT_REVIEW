#!/usr/bin/env python3
"""Exercise AutoReview's actual modified BotEval functions using local synthetic game state.
python3 tests/test_tick.py /path/to/patched/mod [--out new_folder]
The outputs are test fixtures only. No real game, snapshots, model, damage or outcomes.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import raw_inputs
import run_review
import scan

# Adapt the Windows CRT and non-review dependencies to C++17/Linux. No production code edits.
SHIMS = r"""
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <utility>
#include "BotEval.h"

#include <cassert>
#include <unistd.h>
static unsigned long GetCurrentProcessId(){return static_cast<unsigned long>(getpid());}
static int _wfopen_s(FILE** file,const wchar_t* path,const wchar_t* mode){
    std::wstring p(path);
    if(p!=L"case.plan" && p!=L"case.plan.out.csv" && p!=L"case.plan.done") std::abort();
    *file=std::fopen(std::string(p.begin(),p.end()).c_str(),*mode==L'r'?"rb":"wb");
    return *file==nullptr;
}

#include <cstring>
#include <fstream>
#define LOG(...) ((void)0)
#define sprintf_s(dst,...) std::snprintf(dst,sizeof(dst),__VA_ARGS__)
#define sscanf_s std::sscanf
struct LARGE_INTEGER {long long QuadPart = 1;};
void QueryPerformanceCounter(LARGE_INTEGER*) {} void QueryPerformanceFrequency(LARGE_INTEGER*) {}
constexpr int ADDR_BattleSceneSingleton=0, OFFSET_BattleScene_RoundNumber=0;
constexpr int OFFSET_BattleScene_InputSides=8, BATTLE_INPUT_SIDE_STRIDE=4;
constexpr int ADDR_ReplayManagerSingleton=64, OFFSET_ReplayManager_PlaybackFrame=0;
constexpr int OFFSET_ReplayData_RoundLength=128, REPLAY_ROUND_RECORD_SIZE=160;
constexpr int MatchState_Fight=1;
int fakeState=MatchState_Fight;
struct {int* pMatchState=&fakeState;} g_gameVals;
struct CharData {
    int currentHP=10000, heatMeter=0, overdriveMeter=0, hitstun=0, blockstun=0;
    int facingLeft=0, position_x=0, position_y=0, charIndex=0, actionTimeNoHitstop=0, hitstop=0;
    int hitCount=0, comboDamage=0, barrier=8800;
    const char* currentAction="test";
};
struct Entity {
    CharData data;
    bool IsCharDataNullPtr(){return false;}
    CharData* GetData(){return &data;}
};
struct {Entity player1,player2;} g_interfaces;
alignas(16) char memory[0x70000] = {};
char* GetBbcfBaseAdress(){return memory;}
int& cursor(){return *reinterpret_cast<int*>(memory+ADDR_ReplayManagerSingleton+OFFSET_ReplayManager_PlaybackFrame);}
bool canSave=true,canLoad=true;int net=6;
struct SnapshotApparatus {
    int pos=-1;
    int state=0;
    CharData p1,p2;
    char savedInputs[2*BATTLE_INPUT_SIDE_STRIDE];
    bool check_if_valid(CharData*,CharData*){return true;}
    bool save_snapshot_index(int idx){
        pos=cursor();state=fakeState;
        std::memcpy(savedInputs,memory+OFFSET_BattleScene_InputSides,sizeof(savedInputs));
        p1=g_interfaces.player1.data;
        p2=g_interfaces.player2.data;
        return canSave && idx==0;
    }
    bool load_snapshot_index(int idx){
        if(pos<0||idx!=0||!canLoad)return false;
        cursor()=pos;fakeState=state;
        std::memcpy(memory+OFFSET_BattleScene_InputSides,savedInputs,sizeof(savedInputs));
        g_interfaces.player1.data=p1;
        g_interfaces.player2.data=p2;
        return true;
    }
};
namespace BotRuntime {
    struct Health { int networkVersion; };
    Health GetHealth(int){return {net};}
    void LogEnvelopeGuard(){} void ResetTunables(){} bool SetTunable(...){return false;}
    int calls=0, first=-1,last=-1,marker=-1;
    CharData* target=nullptr;
    bool correctSeat=true;
    int EvalStep(CharData* self, CharData*, bool act, int bot=0){
        if(!act) return -1;
        correctSeat &= (self==target && bot==0);
        if(!calls) first=cursor();
        last=cursor();++calls;
        // Known two-word test pattern. No observation, weights, matching or future inputs.
        return marker=(cursor()&1)?0x15:0x26;
    }
    constexpr int kPickOptions=1;
    struct PickRecord{int n=0,chosen=0;bool valid=false;};
    struct TryCombo{};
    void EvalReset(...){} void EvalSeed(...){} void EvalTeacher(...){}
    void EvalSaveMemory(...){} void EvalRestoreMemory(...){}
    void EvalLast(...){} void EvalLastPerf(...){} void EvalLastObject(...){}
    void EvalLastPlan(...){} void EvalLastObjectPlace(...){} void EvalLastGauges(...){}
    void EvalLastSource(std::string&,int&,int&,int&){}
    bool EvalTeacherUsed(){return false;}
    bool EvalLastWasCommitPoint(){return false;} bool EvalCommitPending(){return false;}
    void EvalForcePick(...){} void EvalLastPick(...){} void EvalTryCombos(...){}
}
namespace BotData {
    constexpr int kSelfVariant=58,kAugmentVariant=59;
    int BotKey(...){return 0;} int RealSteam(...){return 0;}
    // HASH_ACTION_FROM_HEADER
}
namespace BotRecorder {
    struct Target{int steamId,character,selfSide,oppChar,selfChar; std::string playerName,filename;};
    void Begin(const Target&){} void Abort(){} void Mark(){} void Restart(...){} void Finish(){} void OnTick(){}
}
struct EnvState{int startFrame=0;} g_env;
bool EnvSearching(){return false;} bool EnvNext(){return false;}
void EnvApply(...){} void EnvTick(...){} void ApplyEnvVariant(...){}
void BranchTick(){std::abort();} void CheckBranchDecision(){std::abort();}
void TryTick(){std::abort();} void TryRestart(){std::abort();} void TryInto(){std::abort();}
const CharData* OwnObject(...){return nullptr;}

"""
DRIVER = r"""
// Apply only the scene observations. The production OnTick chooses when to stop
// and restore. Each replayed marker overlaps its predecessor by design.
void Scene(int scenario,int age,CharData& self,CharData& opp) {
    self=CharData(); opp=CharData();
    self.currentAction=opp.currentAction="CmnActStand";
    if(age<5) return;
    switch(scenario) {
    case 0: // Long conversion, then a tech even with positive hitstun.
        if(age>271){opp.currentHP-=2700; break;}
        opp.hitstun=7;
        opp.currentAction=age<271?"CmnActHitStandLv3":"CmnActUkemiLandNLanding";
        if(age<271) {
            opp.hitCount=1+(age-5)/30;
            opp.comboDamage=300*opp.hitCount;
        }
        opp.currentHP-=age<271?opp.comboDamage:2700;
        break;
    case 1: // Sustained block pressure reaches the outer pressure limit.
        self.blockstun=5; self.currentAction="CmnActMidGuardLoop"; break;
    case 2: // Short block pressure latches the longer minimum.
        if(age<10) { opp.blockstun=8; opp.currentAction="CmnActCrouchGuardLoop"; }
        break;
    case 3: break; // Must forget the longer minimum of the previous window.
    case 4:
        self.currentAction=age<82?"CmnActAirLockWait":"CmnActAirLockReject"; break;
    case 5:
        self.hitstun=4;
        self.currentAction=age<255?"CmnActBDownLoop":"CmnActBurst";
        self.hitCount=3; self.comboDamage=1350; self.currentHP-=1350;
        break;
    case 6: // Leave Fight immediately at KO. WriteKoRow must supply the final HP.
        if(age==32) { fakeState=0; self.currentHP=0; }
        break;
    case 7: // Active reaction at the plan's absolute upper bound.
        opp.currentAction="CmnActGuardBreakStand"; opp.hitstun=6; break;
    }
}

int probeCase(int side,const BotEval::Plan& plan,const std::string& mode){
    using namespace BotEval;
    std::string error;
    assert(Open(L"case.plan",plan,error));
    assert(g_probeJob && g_reviewJob && g_adaptiveReview);
    const auto& windows=plan.jobs.at(0).windows;
    auto* all=reinterpret_cast<uint16_t*>(Manager()+kInputTable);
    std::ifstream f("inputs.bin",std::ios::binary);
    int lengths[3]={};
    for(int r=0;r<3;r++){
        assert(f.read(reinterpret_cast<char*>(&lengths[r]),4));
        *reinterpret_cast<int*>(Manager()+8+OFFSET_ReplayData_RoundLength+r*REPLAY_ROUND_RECORD_SIZE)=lengths[r];
        for(int i=0;i<2;i++)
            assert(f.read(reinterpret_cast<char*>(all+(2*r+i)*kFramesPerRound),2*lengths[r]));
    }
    const std::vector<uint16_t> before(all,all+6*kFramesPerRound);
    auto* self=side?g_interfaces.player2.GetData():g_interfaces.player1.GetData();
    auto* other=side?g_interfaces.player1.GetData():g_interfaces.player2.GetData();
    self->facingLeft=side;
    self->barrier=7600+side;
    BeginReplay(0,side);
    int writes=0,steps=0;
    for(int r=0;r<3 && !ReplayDone();++r){
        *reinterpret_cast<int*>(Base()+OFFSET_BattleScene_RoundNumber)=r+1;
        *reinterpret_cast<int*>(Manager()+kRoundIndex)=r;
        auto* p=all+2*r*kFramesPerRound;
        auto* own=p+side*kFramesPerRound;
        auto* fix=p+(1-side)*kFramesPerRound;
        for(int t=0;t<=lengths[r]&&!ReplayDone();){
            assert(++steps<32000);
            cursor()=t;
            for(int i=0;i<2;++i)
                *reinterpret_cast<uint16_t*>(Base()+OFFSET_BattleScene_InputSides+i*BATTLE_INPUT_SIDE_STRIDE)
                    =t?p[i*kFramesPerRound+t-1]:0;
            if(g_inWindow){
                const int age=t-windows.at(g_next).start;
                self->barrier=7600+side-age;
                if(mode=="probe" && g_next==1 && age==5){fakeState=0; self->currentHP=0;}
                if(mode=="probe" && g_next==2 && age==8){other->currentHP=0;}
            }
            const int restored=g_reviewRestores;
            OnTick();
            // Even during the callback that restores and immediately starts another
            // trial, the other player's entire recording is unchanged.
            assert(!std::memcmp(fix,before.data()+(fix-all),2*kFramesPerRound));
            if(restored!=g_reviewRestores){
                assert(g_reviewRestores==restored+1 && fakeState==MatchState_Fight);
                assert(self->currentHP==10000 && other->currentHP==10000);
                assert(self->barrier==7600+side);
                assert(cursor()==windows.at(restored).start);
                if(!ReplayDone() && windows[g_next].round==r+1 && windows[g_next].start==cursor())
                    assert(g_inWindow && g_overwritten.size()==1);
                else assert(!g_inWindow && g_overwritten.empty());
            }
            if(g_inWindow){
                const auto& w=windows.at(g_next);
                const int i=cursor()-w.start;
                assert(i>=0 && i<w.frames && g_overwritten.size()==(size_t)i+1);
                assert(own[cursor()]==w.probe.at(i));
                assert(g_overwritten.back().second==before[own-all+cursor()]);
                ++writes;
            }
            t=cursor()+1;
        }
    }
    assert(BotRuntime::calls==0 && !g_saved && g_overwritten.empty());
    assert(!std::memcmp(all,before.data(),before.size()*2));
    if(mode=="overflow") assert(!writes && g_reviewBad && !g_reviewRestores);
    else assert(!g_reviewBad && g_reviewRestores==(int)windows.size() && ReplayDone());
    EndReplay();Close();
    std::cout<<"{\"pid\":"<<GetCurrentProcessId()<<",\"steps\":"<<steps
             <<",\"writes\":"<<writes<<",\"rewinds\":"<<g_reviewRestores
             <<",\"bad\":"<<g_reviewBad<<",\"network_version_stub\":"<<g_reviewNet<<"}";
    return 0;
}

int main(int argc,char** argv) {
    using namespace BotEval;
    assert(argc==3);
    const int side=std::atoi(argv[1]);
    const std::string mode=argv[2];
    const bool adaptive=mode=="refauto"||mode=="cfauto";
    const std::vector<int> durations=adaptive?std::vector<int>{271,180,120,60,82,255,32,900}
                                             :std::vector<int>{mode=="cf_ko"?32:120,120};
    const bool ref=mode=="refscan"||mode=="ref_ko"||mode=="no_net"||mode=="refauto";
    net=mode=="no_net"?0:6;
    canSave=mode!="save_failure";
    canLoad=mode!="load_failure";
    Plan parsed;
    std::string error;
    if(mode=="reject" || mode=="parse"){
        const bool ok=LoadPlan(L"case.plan",parsed,error);
        assert(ok==(mode=="parse"));
        return 0;
    }
    assert(LoadPlan(L"case.plan",parsed,error));
    if(mode=="probe" || mode=="overflow" || mode=="repeated")
        return probeCase(side,parsed,mode);
    assert(parsed.jobs.size()==1 && parsed.jobs[0].windows.size()==(ref?3:durations.size()));
    assert(Open(L"case.plan",parsed,error));
    assert(g_reviewJob && g_reviewBad==0 && g_reviewRestores==0 && g_reviewNet==0);
    assert(g_adaptiveReview==adaptive);
    auto* all=reinterpret_cast<uint16_t*>(Manager()+kInputTable);
    std::ifstream f("inputs.bin",std::ios::binary);
    int lengths[3]={};
    for(int r=0;r<3;r++){
        assert(f.read(reinterpret_cast<char*>(&lengths[r]),4));
        assert(lengths[r]>0&&lengths[r]<kFramesPerRound);
        for(int i=0;i<2;i++)
            assert(f.read(reinterpret_cast<char*>(all+(2*r+i)*kFramesPerRound),2*lengths[r]));
    }
    const std::vector<uint16_t> before(all,all+6*kFramesPerRound);
    const auto original=[&](){return !std::memcmp(all,before.data(),before.size()*2);};
    BotRuntime::target=side?g_interfaces.player2.GetData():g_interfaces.player1.GetData();
    auto* opponent=side?g_interfaces.player1.GetData():g_interfaces.player2.GetData();
    BeginReplay(0,side);
    assert(g_reviewNet==net && g_reviewBad==(net?0:1));
    int snapshots=0,writes=0,steps=0,inWindow=0;
    for(int r=0;r<3 && !ReplayDone();++r){
        *reinterpret_cast<int*>(Base()+OFFSET_BattleScene_RoundNumber)=r+1;
        *reinterpret_cast<int*>(Manager()+kRoundIndex)=r;
        auto* p=all+2*r*kFramesPerRound;
        auto* own=p+side*kFramesPerRound;
        auto* other=p+(1-side)*kFramesPerRound;
        for(int t=0;t<=lengths[r]&&!ReplayDone();){
            assert(++steps<20000);
            cursor()=t;
            for(int i=0;i<2;++i)
                *reinterpret_cast<uint16_t*>(Base()+OFFSET_BattleScene_InputSides+i*BATTLE_INPUT_SIDE_STRIDE)
                    =t?p[i*kFramesPerRound+t-1]:0;
            const int anchor=683+12*snapshots;
            if(adaptive)
                Scene(r==1?snapshots:-1,t-anchor,*BotRuntime::target,*opponent);
            if(((mode=="ref_ko"||mode=="refauto") && r==2 && t==lengths[r]) ||
               (mode=="cf_ko" && r==1 && snapshots==0 && t==683+durations[0])) {
                fakeState=0;
                BotRuntime::target->currentHP=0;
            }
            int calls=BotRuntime::calls,rewinds=g_rewinds;
            OnTick();
            assert(!std::memcmp(other,before.data()+(other-all),kFramesPerRound*2));
            if(ref)assert(original() && g_overwritten.empty() && calls==BotRuntime::calls);
            if(BotRuntime::calls!=calls){
                assert(!ref&&r==1&&calls+1==BotRuntime::calls&&BotRuntime::last==t);
                assert(inWindow<durations.at(snapshots) && t==anchor+inWindow);
                assert(own[t]==BotRuntime::marker && !g_overwritten.empty());
                assert(g_overwritten.back().first==own+t && g_overwritten.back().second==before[own-all+t]);
                ++writes; ++inWindow;
            }
            if(g_rewinds!=rewinds){
                assert(inWindow==durations.at(snapshots) && cursor()==anchor);
                if(adaptive && inWindow<900) assert(t==anchor+inWindow);
                assert(fakeState==MatchState_Fight && BotRuntime::target->currentHP==10000);
                assert(original()&&g_overwritten.empty());
                ++snapshots; inWindow=0;
            }
            t=cursor()+1;
        }
    }
    assert(original()&&g_overwritten.empty() && BotRuntime::correctSeat);
    if(mode=="cfscan"||mode=="cf_ko"||mode=="cfauto"){
        assert(ReplayDone() && !inWindow && g_windowsRun==snapshots && snapshots==(int)durations.size());
        assert(g_reviewBad==0&&g_reviewRestores==snapshots);
    }else if(ref){
        assert(!writes&&!snapshots&&!g_reviewRestores&&g_reviewBad==(net?0:1));
    }else assert(g_reviewBad>0);
    EndReplay();Close();
    std::cout<<"{\"pid\":"<<GetCurrentProcessId()<<",\"steps\":"<<steps
             <<",\"writes\":"<<writes<<",\"rewinds\":"<<g_reviewRestores
             <<",\"bad\":"<<g_reviewBad<<",\"network_version_stub\":"<<g_reviewNet<<"}";
}
"""


def build(repo, tmp):
    root = repo / "src/Game/ReplayAi"
    source = (root / "BotEval.cpp").read_text(encoding="utf-8-sig")
    header = (root / "BotEval.h").read_text(encoding="utf-8-sig")
    data = (root / "BotData.h").read_text(encoding="utf-8-sig")
    start = data.index("inline uint32_t HashAction(")
    hash_action = data[start:data.index("\n\t}", start)+3]

    def block(a, b):
        i = source.index(a)
        return source[i:source.index(b, i)]

    # Extract by unique symbols, not by line offsets. Includes the real Open/Close,
    # CSV writer, restore counters and .done receipt. Non-review branch solvers omitted.
    cpp = (SHIMS.replace("// HASH_ACTION_FROM_HEADER", hash_action)
           + block("namespace BotEval\n{", "\tconstexpr int kStageWall")
           + block("\tbool HitReaction(", "\t// still in the combo:")
           + block("\tbool RepeatWindow()", "\t// The bot's decision for the frame")
           + block("\tstruct TryAllState", "\t// this tick's input of the combo")
           + "}\n" + source[source.index("static bool ParseProbe("):] + DRIVER)
    (tmp / "BotEval.h").write_text(header, encoding="utf-8")
    (tmp / "driver.cpp").write_text(cpp, encoding="utf-8")
    subprocess.run(["g++", "-std=c++17", "-fno-strict-aliasing", "-O2", "driver.cpp", "-o", "ticks"],
                   cwd=tmp, check=True, timeout=90)
    return hashlib.sha256(source.encode()).hexdigest()


AUTO_LENGTHS = dict(long_hit_to_tech=271, sustained_guard=180, short_guard=120, neutral=60,
                    throw_escape=82, hit_to_burst=255, ko=32, hard_cap=900)
AUTO_COLS = "self_reaction,opp_reaction,self_hits,opp_hits,self_combo_damage,opp_combo_damage"


def action_hash(name):
    value = 2166136261
    for byte in name.encode("ascii")[:32]:
        value = (value ^ byte) * 16777619 & 0xffffffff
    return f"{value:08X}"


def check_adaptive(log, name, windows, ref, replay, side):
    """Verify real OnTick output directly, independent of how it will be scored."""
    with log.open(encoding="ascii", newline="") as fp:
        rows = csv.DictReader(fp)
        assert rows.fieldnames == (run_review.HEADER + "," + AUTO_COLS).split(",")
        count = 0
        for i, (rd, start, limit) in enumerate(windows):
            n = limit if ref else list(AUTO_LENGTHS.values())[i]
            assert n <= limit
            previous = None
            for frame in range(max(0, start-10), start+n+1):
                row = next(rows)
                count += 1
                assert None not in row and None not in row.values()
                assert [row[k] for k in ("job", "file", "kind", "round", "window", "frame")] == [
                    "0", name, "refauto" if ref else "cfauto", str(rd), str(i), str(frame)]
                ko = (rd == 3 if ref else i == 6) and frame == start+n
                if ko:
                    assert row == dict(previous, frame=str(frame), self_hp="0")
                    continue
                active = not ref and start <= frame < start+n
                assert int(row["bot"]) == int(active)
                assert int(row["bot_input"]) == ((0x15 if frame % 2 else 0x26) if active else -1)
                used = (int(previous["bot_input"]) if not ref and frame > start else
                        int(replay.rounds[rd-1][frame-1, side]) if frame else 0)
                assert int(row["used_input"]) == int(row["table_prev"]) == used
                age = frame-(683 if ref else start)
                scenario = (0 if rd == 2 else -1) if ref else i
                flags = [0, 0, 0, 0, 0, 0]
                if scenario == 0 and 5 <= age < 271:
                    hits = 1+(age-5)//30
                    flags = [0, 1, 0, hits, 0, 300*hits]
                    assert row["opp_action"] == action_hash("CmnActHitStandLv3")
                    assert int(row["opp_hp"]) == 10000-300*hits
                elif scenario == 0 and age == 271:
                    flags[1] = 2
                    assert row["opp_action"] == action_hash("CmnActUkemiLandNLanding")
                    assert row["opp_hitstun"] == "7" and row["opp_hp"] == "7300"
                elif scenario == 1 and age >= 5:
                    flags[0] = 4
                    assert row["self_blockstun"] == "5"
                elif scenario == 2 and 5 <= age < 10:
                    flags[1] = 4
                    assert row["opp_blockstun"] == "8"
                elif scenario == 4 and age >= 5:
                    flags[0] = 16 if age < 82 else 8
                elif scenario == 5 and age >= 5:
                    flags = [1 if age < 255 else 8, 0, 3, 0, 1350, 0]
                    assert row["self_hitstun"] == "4" and row["self_hp"] == "8650"
                elif scenario == 7 and age >= 5:
                    flags[1] = 1
                assert [int(row[k]) for k in AUTO_COLS.split(",")] == flags
                previous = row
        assert next(rows, None) is None
        return count


def fixture(tmp, side, replay, name, mode, out, reference):
    adaptive = mode in {"refauto", "cfauto"}
    ref = mode in {"refscan", "ref_ko", "no_net", "refauto"}
    windows = ([(r, 0, len(pair)) for r, pair in enumerate(replay.rounds, 1)] if ref
               else [(2, 683+12*i, AUTO_LENGTHS["hard_cap"]) for i in range(len(AUTO_LENGTHS))] if adaptive
               else [(2, 683, 120), (2, 695, 120)])
    p = run_review.Plan(912100, replay.chars[side], 120, replay.players[side], 42, name, 2, 683)
    plan = tmp / "case.plan"
    plan.write_bytes(scan.plan(p, windows, 1, ref, adaptive=True) if adaptive
                     else scan.plan(p, windows, 1, ref))
    result = subprocess.run(["./ticks", str(side), mode], cwd=tmp, check=True,
                            stdout=subprocess.PIPE, text=True, timeout=40)
    summary = json.loads(result.stdout)
    log, done = tmp / "case.plan.out.csv", tmp / "case.plan.done"
    pid = summary.pop('pid')
    assert done.read_text().splitlines() == [
        f"1 1 pid {pid} end",
        f"BBSCAN{2 if adaptive else 1} {summary['rewinds']} {summary['bad']} {summary['network_version_stub']}"]
    if adaptive:
        rewinds = 0 if ref else len(windows)
        assert scan.receipt(plan, pid, 1, rewinds, adaptive=True) == 6
        try:
            scan.receipt(plan, pid, 1, rewinds)
        except ValueError:
            pass
        else:
            raise AssertionError("BBSCAN2 accepted as BBSCAN1")
        summary["rows"] = check_adaptive(log, name, windows, ref, replay, side)
        if not ref:
            assert summary["writes"] == sum(AUTO_LENGTHS.values())
            summary["verified_lengths"] = AUTO_LENGTHS
    elif mode in {"refscan", "cfscan", "ref_ko", "cf_ko"}:
        lengths = [32 if mode == "cf_ko" else 120, 120]
        assert scan.receipt(plan, pid, 1, 0 if ref else 2) == 6
        if ref:
            states = scan.baseline(log, p, replay, side, windows, set())
            assert [len(states[r]) for r in (1, 2, 3)] == [len(pair)+1 for pair in replay.rounds]
            if mode == "refscan":
                reference.update(states)
            else:
                assert states[3][len(replay.rounds[2])].dead()
        else:
            groups, audit = scan.evaluate(log, p, replay, side, windows, 1, set(), reference)
            assert len(groups) == 2 and not any(row['failed'] for row in audit)
            for pnt, (_, start, _), n in zip(groups, windows, lengths):
                run = pnt['runs'][0]
                assert pnt['frame'] == start and run['length'] == n
                assert run['ghost']['taken'] == (10000 if n == 32 else 0)
                assert run['original']['taken'] == 0
                assert [(a, b) for a, _, b in run['inputs']] == [
                    (int(pair[side]), int(pair[1-side])) for pair in replay.rounds[1][start:start+n]]
            summary["validated_groups"] = len(groups)
        with log.open(encoding="ascii", newline="") as source:
            assert source.readline().strip() == run_review.HEADER
            source.seek(0)
            rows = list(csv.DictReader(source))
        expected = ([(r, r - 1, t, False) for r, pair in enumerate(replay.rounds, 1)
                     for t in range(len(pair)+1)] if ref else
                    [(2, j, t, start <= t < start+120) for j, start in enumerate([683, 695])
                     for t in range(start-10, start+lengths[j]+1)])
        assert len(rows) == len(expected)
        for row, (rd, win, frame, acting) in zip(rows, expected):
            assert [row[c] for c in ("file", "kind", "round", "window", "frame", "bot")] == [
                name, "refscan" if ref else "cfscan", str(rd), str(win), str(frame), str(int(acting))]
            if (mode == "ref_ko" and row is rows[-1]) or (mode == "cf_ko" and win == 0 and frame == 715):
                assert int(row["self_hp"]) == 0
                continue
            assert int(row["bot_input"]) == ((0x15 if frame % 2 else 0x26) if acting else -1)
            if not ref and frame > (683, 695)[win]:
                used = 0x15 if (frame-1) % 2 else 0x26
            else:
                used = int(replay.rounds[rd - 1][frame - 1, side]) if frame else 0
            assert int(row["used_input"]) == int(row["table_prev"]) == used
        summary["rows"] = len(rows)
        if out and mode in {"refscan", "cfscan"}:
            key = mode + ("-p2" if side else "")
            for ext, path in [(".csv", log), (".done", done)]:
                with (out / (key+ext)).open("xb") as dest:
                    dest.write(path.read_bytes())
    else:
        try:
            scan.receipt(plan, pid, 1, 0 if ref else 2)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{mode} unexpectedly passed receipt validation")
    return summary


def probe_fixture(tmp,side,replay,sample):
    import defense
    name=next(f for f in run_review._aliases(sample) if f.startswith('L'))
    p=run_review.Plan(912100,replay.chars[side],900,replay.players[side] if side==0 else -2,42,name,2,683)
    plan=tmp/'case.plan'
    def run(mode,data):
        plan.write_bytes(data)
        return subprocess.run(['./ticks',str(side),mode],cwd=tmp,check=True,
                              stdout=subprocess.PIPE,text=True,timeout=40).stdout
    rows=[(1,808,[0x31]*180),(1,808,[5,0x16]*22),(1,808,[0x11]*13),(1,808,[0xf9]),
          (1,809,[1,2,3,4,5,6,7,8,9]),(2,501,[0x33]*120)]
    sizes=[180,5,8,1,9,120]
    data=defense.plan(p,rows)
    summary=json.loads(run('probe',data))
    assert summary['writes']==sum(sizes)
    pid=summary.pop('pid')
    assert scan.receipt(plan,pid,1,len(rows),adaptive=True,probe=True)==6
    csv_path=tmp/'case.plan.out.csv'
    with csv_path.open() as f:
        stream=csv.DictReader(f)
        assert stream.fieldnames==(run_review.HEADER+','+AUTO_COLS+',self_barrier').split(',')
        assert all(r['src_file']=='' and r['src_frame']=='-1' and r['kind']=='dfprobe' for r in stream)
    wins=[(rd,k,len(seq)) for rd,k,seq in rows]
    chunks=list(scan.stream(csv_path,name,wins,1,set(),False,adaptive=True,probe=True))
    assert len(chunks)==len(rows)
    for i,((j,n),frames) in enumerate(chunks):
        assert (j,n)==(0,i)
        rd,start,seq=rows[i]
        end=start+sizes[i]
        assert max(frames)==end
        for t in range(start,end+1):
            tick=frames[t]
            assert tick.active==(t<end)
            assert tick.decision==(seq[t-start] if t<end else -1)
            assert tick.state.face==side and tick.barrier==7600+side-(t-start)
            if t==end and i in (1,2):
                assert tick.state.dead()
                continue
            scan.verify_input(tick,seq[t-start-1] if t>start else int(replay.rounds[rd-1][t-1,side]))
    base=defense.plan(p,[(1,800,[5,5]),(1,801,[0x33])])
    bad=[base.replace(b'probe 0505',b'probe '+word) for word in
         (b'0500',b'0510',b'050a',b'05gg',b'050',b'050505',b'05A5',b'0505 extra')]
    bad.extend([base+b'probe 05\n',base.replace(b'probe 33\n',b''),
                base.replace(b'1:801',b'1:799'),base.replace(b'1:801',b'6:801'),
                base.replace(b'1:801',b'1:0'),base.replace(b'1:801',b'1:14400'),
                base.replace(b'rewind 1',b'rewind 0'),base.replace(b'realbot 1',b'realbot 0'),
                base.replace(b'@0',b'@2'),base.replace(b'@0',b'opp 12 1\n@0'),
                base.replace(b'@0',b'set extend 1\n@0'),base.replace(b'@0',b'set repeat 2\n@0'),
                base.replace(b'dfprobe:2',b'cfauto:2'),base.replace(b'dfprobe:2',b'dfprobe:181'),
                base.replace(b'dfprobe:2',b'dfprobe:2x'),base.replace(name.encode(),b'not-a-replay'),
                base.replace(b'@0',b'@0 '+name.encode()+b' 1:799:dfprobe:2\n@0')])
    for invalid in bad:run('reject',invalid)
    stress=defense.plan(p,[(2,501,[1+(i%9)]) for i in range(512)])
    run('reject',stress.replace(b' 2:501:dfprobe:1',b' 2:501:dfprobe:1 2:501:dfprobe:1',1)+b'probe 05\n')
    limit=json.loads(run('repeated',stress))
    assert limit['rewinds']==limit['writes']==512
    maximum=defense.plan(p,[(2,501,[5]*180)]*512)
    run('parse',maximum)
    overflow=defense.plan(p,[(1,len(replay.rounds[0])-12,[5]*13)])
    result=json.loads(run('overflow',overflow))
    assert result['bad'] and not result['rewinds']
    summary.update(verified_lengths=sizes,malformed_rejected=len(bad)+1,
                   repeated_windows=limit['rewinds'],max_plan_bytes=len(maximum),round_overflow_refused=True)
    return summary

def verify(repo, out=None):
    import demo
    sample = demo.example_bytes()
    replay = raw_inputs.decode(sample)
    assert replay.chars == (0, 1) and len(replay.rounds) == 3
    name = next(n for n in run_review._aliases(sample) if not n.startswith("L"))
    with tempfile.TemporaryDirectory() as temp:
        tmp = Path(temp)
        sha = build(Path(repo), tmp)
        with (tmp / "inputs.bin").open("wb") as f:
            for pair in replay.rounds:
                f.write(len(pair).to_bytes(4, "little"))
                f.write(pair.T.astype("<u2", copy=False).tobytes())
        if out:
            out = Path(out)
            out.mkdir(exist_ok=True, parents=True)
        cases = {}
        for side in (0, 1):
            modes = ["refscan", "cfscan", "ref_ko", "cf_ko", "save_failure", "load_failure", "no_net",
                     "refauto", "cfauto"]
            reference = {}
            cases[f"P{side+1}"] = {m: fixture(tmp, side, replay, name, m, out, reference) for m in modes}
            cases[f"P{side+1}"]['dfprobe']=probe_fixture(tmp,side,replay,sample)
    return {"synthetic": True, "note": "Synthetic .dat inputs. Mock clock, character states, snapshot and bot.",
            "source_sha256": sha, "round_lengths": list(map(len, replay.rounds)), "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.repo, args.out), indent=2))
