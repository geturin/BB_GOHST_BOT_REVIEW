"""Native training dispatch and audit checks. Optional argument: source of the patched mod."""
from pathlib import Path
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zlib

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import ghost_setup as gs
import install_im

MOD = HERE.parent / "mod"
if not MOD.is_dir(): MOD = HERE.parent / "ghost/mod"
if __name__ == "__main__" and len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
    MOD = Path(sys.argv.pop(1)).resolve()


class CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = gs.corpus(exclude=HERE/"sample.dat")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.game = Path(folder.name)
        self.ai = self.game/"BBCF_IM"/"ReplayAI"

    def test_both_sources(self):
        other = gs.corpus(source=911001, exclude=HERE/"sample.dat")
        for c in (self.c, other):
            self.assertEqual(len(c.picks), 106)
            self.assertEqual({p.side for p in c.picks}, {0, 1})
            for p in c.picks:
                self.assertEqual(gs.raw_inputs.decode(p.raw).players[p.side], c.player)
                self.assertEqual(p.chars[p.side], 0)
        self.assertNotEqual(self.c.player, other.player)
        self.assertEqual(len({p.name for p in self.c.picks + other.picks}), 212)

    def test_custom_and_exclusion(self):
        files = self.game/"own"
        files.mkdir()
        for i, p in enumerate(self.c.picks[:6]):
            (files/f"file-{i}.dat").write_bytes(p.raw)
        (files/"duplicate.dat").write_bytes(self.c.picks[0].raw)
        cfg = dict(replays=files, player=self.c.player, character=0, exclude=files/"file-2.dat")
        c = gs.corpus(**cfg)
        self.assertEqual(len(c.picks), 5)
        self.assertTrue(all(p.name.startswith("L") and p.raw != c.exclude for p in c.picks))
        (files/"file-1.dat").unlink()
        with self.assertRaisesRegex(ValueError, "5 场"):
            gs.corpus(**cfg)
        with self.assertRaises(ValueError):
            gs.corpus(pack=files/"file-0.dat")

    def test_dry_run_and_protection(self):
        dll = self.game/"dinput8.dll"
        old = b'BBTRAIN1,BBSCAN1,BBDEVICE '
        with mock.patch.object(install_im, "game_exe", return_value=self.game/"BBCF.exe"):
            dll.write_bytes(old)
            with self.assertRaises(ValueError):
                gs._preflight(self.game, self.c)
            dll.write_bytes(old+b',ReFrame-Progress-v2')
            gs.build(self.game, self.c, install_cpu=True)
            self.assertFalse(self.ai.parent.exists())
            preexisting = self.ai/"Trainer"
            preexisting.mkdir(parents=True)
            (preexisting/"precious").write_bytes(b'preserve')
            with self.assertRaisesRegex(ValueError, "Trainer"):
                gs._preflight(self.game, self.c)
            self.assertEqual((preexisting/"precious").read_bytes(), b'preserve')
            (preexisting/"precious").unlink()
            preexisting.rmdir()
            (self.ai/"Cache").mkdir()
            conflict = self.ai/"Cache"/self.c.picks[-1].name
            conflict.write_bytes(b'older')
            with self.assertRaisesRegex(ValueError, "缓存"):
                gs._preflight(self.game, self.c)
            self.assertEqual(conflict.read_bytes(), b'older')
            self.assertFalse((self.ai/"Bots").exists())

    def test_scanner_audit(self):
        # Synthetic v8 fixture bodies and synthetic network, only for validating the formats.
        key = 870561
        folder = gs._stage(self.ai, self.c, key)
        with self.assertRaises(FileExistsError):
            gs._stage(self.ai, self.c, key)
        self.assertEqual((folder/"list.txt").read_bytes(), self.c.listing())
        entries = self.c.picks[:5]
        with (folder/"frames.bin").open("wb") as f, (folder/"replays.txt").open("wb") as names:
            count = 300
            payload = zlib.compress(bytes(gs.reader._WIDTH * count))
            for p in entries:
                head = bytearray(gs.reader._HEADER.pack(gs.reader._MAGIC, 8, p.side, p.chars[1-p.side], count,
                                                        len(payload), p.name.encode(), 0))
                head[19] = 1
                f.write(head)
                f.write(payload)
                names.write((p.name+"\n").encode("ascii"))
        (folder/"bot.ini").write_text(f"[Bot]\nSteamId={key}\nCharacter=0\nReplays=5\n", encoding="utf-8")
        na, h, num = 80, 16, 256
        # Model in the same order as the external training script's tensors.
        shapes = [42, 42, 22, 22, na*48, na*48, na*16, 9*8, h*(48+48+16*5+8+num), h]
        shapes += [3*h*h, 3*h*h, 3*h, 3*h]*2
        shapes += [na*h, na, na*16, 9*(h+16), 9, 16*(h+16+9), 16]
        model = struct.pack("<6I", 0x4E4E4242, 6, na, h, num, na-1) + bytes(4*(na-1+sum(shapes)))
        (folder/"model.bin").write_bytes(model)
        event = ("done", 100, 5, 101, 0, 5*count)
        self.assertEqual(gs._validate(folder, key, self.c, event), gs.hashlib.sha256(model).hexdigest())
        (folder/"model.bin").write_bytes(model[:-1])
        with self.assertRaisesRegex(ValueError, "权重"):
            gs._validate(folder, key, self.c, event)
        with (folder/"frames.bin").open("r+b") as stream:
            stream.seek(6)
            stream.write(bytes([1-entries[0].side]))
        with self.assertRaisesRegex(ValueError, "座位"):
            gs._validate(folder, key, self.c, event)

    def test_worker_receipt(self):
        log = self.game/"task.progress"
        log.write_bytes(b"BBTRAIN1 12 861234 0 boot 0 0 0 0 0 ReFrame-Progress-v2\n")
        self.assertEqual(gs._event(log, 12, 861234, 0)[0], "boot")
        log.write_bytes(b"BBTRAIN1 12 861234 0 prepare 0 0 0 0 0 \n")
        self.assertEqual(gs._event(log, 12, 861234, 0)[0], "prepare")
        log.write_bytes(b"BBTRAIN1 12 861234 0 train 91 5 1 0 12000 \nBBTRAIN1 1")
        self.assertEqual(gs._event(log, 12, 861234, 0), ("train", 91, 5, 1, 0, 12000))
        with self.assertRaises(ValueError):
            gs._event(log, 10, 861234, 0)
        proc = mock.Mock(pid=12)
        proc.poll.return_value = 0
        with self.assertRaises(ValueError):
            gs._wait(proc, log, 861234, 0, 10)
        proc.terminate.assert_not_called()
        proc.poll.return_value = None
        log.write_bytes(b"BBTRAIN1 12 861234 0 train_error -1 5 1 0 12000 simulated\n")
        with self.assertRaisesRegex(ValueError, "simulated"):
            gs._wait(proc, log, 861234, 0, 10)
        proc.terminate.assert_called_once()

    def test_fast_failure_before_progress(self):
        proc = mock.Mock(pid=12)
        proc.poll.return_value = 3221226505
        with self.assertRaisesRegex(ValueError, "0xC0000409"):
            gs._wait(proc, self.game/"missing.progress", 861234, 0, 10)
        proc.terminate.assert_not_called()

    def test_installed_device_isolation(self):
        self.assertFalse(gs.tools_ready(self.ai, "cuda128"))
        self.assertEqual(gs.trainer_path(self.ai, "cuda128"), self.ai/"Trainer")
        for mode, folder, build, version in (("cpu", "Trainer", "cpu", "2.6.0+cpu"),
                                             ("cuda124", "TrainerCUDA124", "gpu", "2.6.0+cu124"),
                                             ("cuda128", "TrainerCUDA128", "gpu", "2.8.0+cu128")):
            path = self.ai/folder
            self.assertEqual(gs.trainer_path(self.ai, mode), path)
            self.assertFalse(gs.tools_ready(self.ai, mode))
            (path/"python").mkdir(parents=True)
            (path/"python"/"python.exe").write_bytes(b"sample")
            (path/"installed.ini").write_text(f"[Trainer]\nBuild={build}\nCheck=TOOLS {version} True\n")
            self.assertTrue(gs.tools_ready(self.ai, mode))
        self.assertIn("cpu", (self.ai/"Trainer"/"installed.ini").read_text())
        (self.ai/"TrainerCUDA128"/"installed.ini").write_text("[Trainer]\nBuild=cpu\n")
        with self.assertRaisesRegex(ValueError, "不同版本"):
            gs.tools_ready(self.ai, "cuda128")
        with self.assertRaisesRegex(ValueError, "授权"):
            gs._resolve(self.ai, "cuda128", install_cpu=True)
        self.assertEqual(gs._resolve(self.ai, "auto", install_gpu=True), "cuda128")

    def test_gpu_receipt_and_env(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            gpu = gs._env(812345, "cuda128", True, 2)
        with mock.patch.dict(os.environ, {"CUDA_VISIBLE_DEVICES": "3,5"}):
            self.assertEqual(gs._env(812345, "cuda128", False, 1)["CUDA_VISIBLE_DEVICES"], "5")
            with self.assertRaisesRegex(ValueError, "不可见"):
                gs._env(812345, "cuda128", False, 2)
        self.assertEqual(gpu["CUDA_VISIBLE_DEVICES"], "2")
        self.assertEqual(gpu["BBCF_IM_REVIEW_SEPARATE"], "1")
        self.assertEqual(gpu["BBCF_IM_REVIEW_DEVICE"], "3")
        self.assertEqual(gs._env(812345, "cpu", False, None)["CUDA_VISIBLE_DEVICES"], "-1")
        log = self.game/"device.progress"
        log.write_bytes(b"BBTRAIN1 12 861234 0 done 100 5 1 0 12000 cuda128 Test GPU\n")
        self.assertEqual(gs._event(log, 12, 861234, 0, "cuda128")[0], "done")
        for wrong in (b"cuda124 Test GPU", b"cpu processor", b""):
            log.write_bytes(b"BBTRAIN1 12 861234 0 done 100 5 1 0 12000 " + wrong + b"\n")
            with self.assertRaisesRegex(ValueError, "未确认"):
                gs._event(log, 12, 861234, 0, "cuda128")


# No Windows API, game or network. Compile the actual worker dispatcher with synthetic
# trainer/engine transitions. The scanner and v8/model audits above are separate tests.
STUBS = r"""
#include <cassert>
#include <cstring>
#include <cstdio>
#include <string>
#include <vector>
#include <set>
#include <algorithm>
#include <fstream>
#include <fcntl.h>
#include <unistd.h>
using DWORD=unsigned long;
using HANDLE=int;
constexpr int ERROR_FILE_NOT_FOUND=2, GetFileExInfoStandard=0, FALSE=0;
constexpr int GENERIC_READ=1, GENERIC_WRITE=2, FILE_SHARE_READ=3, CREATE_NEW=4,
    OPEN_EXISTING=5, FILE_ATTRIBUTE_NORMAL=6, INVALID_HANDLE_VALUE=-1;
constexpr unsigned INVALID_FILE_ATTRIBUTES=0xffffffffu, FILE_ATTRIBUTE_DIRECTORY=16,
                   FILE_ATTRIBUTE_REPARSE_POINT=1024;
struct WIN32_FILE_ATTRIBUTE_DATA {unsigned dwFileAttributes=0, nFileSizeHigh=0, nFileSizeLow=65536;};
std::string mode;
std::wstring minimum, opponentEnv;
int offered=5, recorded=5, target=1;
unsigned GetFileAttributesW(const wchar_t* name) {
    return mode=="partial"&&wcsstr(name,L"Trainer")?16:INVALID_FILE_ATTRIBUTES;
}
bool GetFileAttributesExW(const wchar_t*,int,WIN32_FILE_ATTRIBUTE_DATA* x) {
    if(mode=="short")x->nFileSizeLow=999;
    return true;
}
int GetLastError(){return ERROR_FILE_NOT_FOUND;}
DWORD GetCurrentProcessId(){return 12;}
int GetCurrentProcess(){return 7;}
int exitCode=-1;
void TerminateProcess(int h,int code){assert(h==7);exitCode=code;}
unsigned GetEnvironmentVariableW(const wchar_t* name, wchar_t* out, int size){
    if(mode=="normal")return 0;
    if(!wcscmp(name,L"BBCF_IM_REVIEW_MINIMUM")){
        if(minimum.size()>=size)return minimum.size()+1;
        wcscpy(out,minimum.c_str());return minimum.size();
    }
    if(!wcscmp(name,L"BBCF_IM_REVIEW_OPPONENT")){
        if(opponentEnv.size()>=size)return opponentEnv.size()+1;
        wcscpy(out,opponentEnv.c_str());return opponentEnv.size();
    }
    if(wcsstr(name,L"DEVICE")){
        *out=mode=="gpu124"?L'2':(mode=="gpu128"||mode=="silent_cpu"||mode=="cpu_tools")?L'3':L'1';
        out[1]=0;return 1;
    }
    if(wcsstr(name,L"SEPARATE")){wcscpy(out,L"1");return 1;}
    wcscpy(out,L"861234");return 6;
}
#define LOG(...) ((void)0)
std::wstring GamePathW(const std::wstring& text){return text;}
// Do not route file creation through Linux fopen. Its mode parser accepts flags the
// linked Universal CRT rejects. Check actual Win32 flags and emulate exclusivity.
HANDLE CreateFileW(const wchar_t* path,int access,int share,void*,int create,int attr,void*){
    assert(share==FILE_SHARE_READ && attr==FILE_ATTRIBUTE_NORMAL);
    const std::wstring request=L"BBCF_IM\\review_train_861234.txt";
    if(access==GENERIC_READ){
        assert(path==request && create==OPEN_EXISTING);
        return open("task",O_RDONLY);
    }
    assert(access==GENERIC_WRITE && path==request+L".progress" && create==CREATE_NEW);
    return open("events",O_WRONLY|O_EXCL|O_CREAT,0600);
}
bool ReadFile(HANDLE fd,char* buffer,DWORD n,DWORD* got,void*){
    auto size=read(fd,buffer,n);if(size<0)return false;
    *got=size;return true;
}
bool WriteFile(HANDLE fd,const char* bytes,DWORD n,DWORD* put,void*){
    if(mode=="ioerror")return false;
    auto size=write(fd,bytes,n);if(size<0)return false;
    *put=size;return true;
}
void CloseHandle(HANDLE fd){assert(!close(fd));}
std::string utf16_to_utf8(const std::wstring&){return "verified";}
namespace BotData {
 bool IsList(int key){return key>=1000 && key<1000000;}
 std::wstring BotFolder(int,int){return L"folder";}
 std::wstring ReadCustom(int,int,const wchar_t*){return L"title";}
}
namespace BotList {
 struct Pick {std::string id;int side=0,character[2]={0,1};};
 std::vector<Pick> ReadList(int,int){
    std::vector<Pick> out;
    for(int i=1;i<=offered;++i){
        Pick p;
        auto v=std::to_string(i);
        p.id=i==1?"L0000000000000001.dat":std::string(25-v.size(),'0')+v+".dat";
        p.side=i%2;
        p.character[p.side]=0;
        p.character[1-p.side]=mode=="wrong_list" && i==offered ? 1 : target;
        out.push_back(p);
    }
    return out;
 }
}
namespace BotRecorder{
 struct Recorded {std::string id; int side=0,selfChar=-1,oppChar=-1,frames=300;bool foreign=false;};
 bool ReadRecorded(int key,int character,std::vector<Recorded>& out){
    assert(!opponentEnv.empty() && key==801111 && character==0);
    auto list=BotList::ReadList(key,character);
    for(int i=0;i<recorded;++i){
        const auto& p=list.at(i);
        out.push_back({p.id,p.side,-1,p.character[1-p.side]});
    }
    if(mode=="bad_recording_duplicate")out[0]=out[1];
    if(mode=="bad_recording_opponent")out.back().oppChar=1;
    if(mode=="bad_recording_seat")out[0].side=1-out[0].side;
    if(mode=="bad_recording_foreign")out[0].foreign=true;
    if(mode=="bad_recording_empty")out[0].frames=0;
    if(mode=="bad_recording_self")out[0].selfChar=33;
    if(mode=="bad_recording_unknown")out[0].id="other.dat";
    if(mode=="bad_recording_header")out.pop_back();
    return mode!="bad_recording_read";
 }
}
namespace ReplayDb{
 bool PlayerAllowsBots(unsigned long long){return true;}
 std::wstring CachePath(const std::string&){return L"cache";}
}
namespace BotPipeline{ struct S{bool active=false;}; S GetStatus(){return {};}}
namespace BotNet{
 struct Model{bool hasVictim=true;};
 bool Load(const std::wstring&,Model&,std::string&){return mode!="badnet";}
}
namespace BotTrainer{
 // REVIEW_FUNCTIONS
 std::string ReviewDeviceName(){
    if(mode=="gpu124")return "cuda124 Test";
    if(mode=="gpu128")return "cuda128 Test";
    return "cpu processor";
 }
 enum Phase {Phase_Idle,Phase_Install,Phase_Train};
 enum Job {Job_TrainFull};
 struct T {
    bool installed=true, lastOk=true, lastTrainingDone=false, gpuBuild=false;
    unsigned finishedCount=0, steamId=0;
    Phase phase=Phase_Idle;
    Job lastJob=Job_TrainFull;
    int character=-1;
    float progress=.5f;
    std::string error;
 } t;
 bool Busy(){return t.phase!=Phase_Idle;}
 T GetStatus(){return t;}
 bool training=false,installing=false;
 void Install(bool gpu){
    assert(gpu==(ReviewDevice()!=1)&&!t.installed);installing=true;t.phase=Phase_Install;t.gpuBuild=gpu;
 }
 void Train(int id,int character,bool test){
    assert(t.installed && !test && id==801111 && character==0);
    training=true;t.phase=Phase_Train;t.steamId=id;t.character=character;
 }
}
namespace BotBuilder{
 enum Stage {Stage_Running,Stage_Done};
 struct Request {unsigned long long steamId=0;int character=-1,workers=-1,replayCount=0;
                   bool fromList=false;std::string playerName;};
 struct Status {Request request;Stage stage=Stage_Done;int recorded=0,skipped=0,partial=0;
                long long frames=0;std::string message;} status;
 bool CanStartHere(std::string&){return mode!="wait_menu";}
 bool Busy(){return status.stage==Stage_Running;}
 Status GetStatus(){return status;}
 bool Start(const Request& req,std::string&){
    assert(req.steamId==801111 && req.replayCount==offered && req.fromList && req.workers==0);
    status.request=req;status.stage=Stage_Running;return true;
 }
#include "ReviewTraining.inl"
}
int main(int argc,char** argv){
 using namespace BotBuilder;
 mode=argv[1];
 if(argc>=5){
    const std::string arg=argv[2];
    minimum.assign(arg.begin(),arg.end());
    offered=std::stoi(argv[3]);recorded=std::stoi(argv[4]);
 }
 if(argc==7){
    const std::string arg=argv[5];
    opponentEnv.assign(arg.begin(),arg.end());
    target=std::stoi(argv[6]);
 }
 auto& t=BotTrainer::t;
 t.installed=mode!="install" && mode!="partial" && mode!="decline" && mode!="gpu128";
 t.gpuBuild=mode=="gpu124" || mode=="silent_cpu";
 if(mode=="normal"){assert(!ReviewTrainingTick(861234));return 0;}
 if(mode=="conflict" || mode=="invalid" || mode=="ioerror"){
    assert(ReviewTrainingTick(861234));
    assert(exitCode==1 && !Busy() && !BotTrainer::installing && !BotTrainer::training);
    return 0;
 }
 auto profile=BotTrainer::ReviewDevice();
 const auto probe=BotTrainer::DeviceProbe(profile);
 std::ofstream("probe")<<std::string(probe.begin(),probe.end());
 if(mode=="gpu128")assert(BotTrainer::ReviewTrainingRoot().find(L"TrainerCUDA128")!=std::wstring::npos);
 if(mode=="gpu124")assert(BotTrainer::ReviewTrainingRoot().find(L"TrainerCUDA124")!=std::wstring::npos);
 assert(ReviewTrainingTick(861234));
 {
    std::ifstream input("events");
    std::string line;
    assert(std::getline(input,line));
    assert(line=="BBTRAIN1 12 801111 0 boot 0 0 0 0 0 ReFrame-Progress-v2");
    assert(!std::getline(input,line));
 }
 for(int i=1;i<119;i++)assert(ReviewTrainingTick(861234));
 assert(!Busy()&&!BotTrainer::Busy()&&exitCode==-1);
 if(mode=="wait_menu")return 0;
 ReviewTrainingTick(861234);
 if(mode=="decline"||mode=="partial"||mode=="short"||mode=="cpu_tools"||mode=="minimum_invalid"||mode=="wrong_list"){
    assert(exitCode==1 && !BotTrainer::installing && !Busy());return 0;
 }
 if(mode=="install" || mode=="gpu128"){
    assert(BotTrainer::installing && !Busy());ReviewTrainingTick(861234);
    t.installed=true;t.phase=BotTrainer::Phase_Idle;++t.finishedCount;
    ReviewTrainingTick(861234);
 }
 assert(Busy()&&!BotTrainer::training);
 status.recorded=mode=="few"?4:recorded;
 status.skipped=offered-status.recorded;status.frames=1500;
 ReviewTrainingTick(861234);
 status.stage=Stage_Done;
 ReviewTrainingTick(861234);
 if(mode=="few" || mode=="minimum_fail" || mode.find("bad_recording_")==0){
    assert(exitCode==1&&!BotTrainer::training);return 0;
 }
 assert(BotTrainer::training);
 ReviewTrainingTick(861234);
 t.lastTrainingDone=true;t.phase=BotTrainer::Phase_Idle;++t.finishedCount;
 ReviewTrainingTick(861234);
 assert(exitCode==(mode=="badnet"||mode=="silent_cpu"?1:0));
}
"""


class Dispatcher(unittest.TestCase):
    def test_native(self):
        replay = MOD / "src/Game/ReplayAi"
        if not (replay/"ReviewTraining.inl").exists() or not shutil.which("g++"):
            self.skipTest("needs patched source and Linux g++")
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            src = (replay/"BotTrainer.cpp").read_text(encoding="utf-8-sig")
            methods = src[src.index("int ReviewDevice()"):src.index("namespace\n{",src.index("int ReviewDevice()"))]
            methods += src[src.index("    std::wstring DeviceProbe("):src.index("    std::string g_reviewDeviceName;")]
            (tmp/"main.cpp").write_text(STUBS.replace("// REVIEW_FUNCTIONS", methods), encoding="utf8")
            subprocess.run(["g++", "-std=c++14", "-I", str(replay), "main.cpp", "-o", "job"],
                           check=True, cwd=tmp)
            self.check_invalid_requests(tmp)
            self.check_minimum(tmp)
            self.check_opponent(tmp)
            for mode, stage in (("normal", None), ("ready", "done"), ("install", "done"),
                                ("wait_menu", "boot"),
                                ("decline", "need_tools"), ("partial", "existing_tools"),
                                ("short", "request_error"), ("few", "too_few"), ("badnet", "model_error"),
                                ("gpu124", "done"), ("gpu128", "done"), ("cpu_tools", "device_error"),
                                ("silent_cpu", "device_error")):
                folder = tmp/mode
                folder.mkdir()
                install = 3 if mode == "gpu128" else 1 if mode in ("install", "partial") else 0
                (folder/"task").write_text(f"BBTRAIN1 861234 801111 0 5 76561197960265729 {install}\n")
                subprocess.run([str(tmp/"job"), mode], cwd=folder, check=True)
                if not stage:
                    self.assertFalse((folder/"events").exists())
                    continue
                lines = (folder/"events").read_text().splitlines()
                self.assertEqual(lines[0].split()[4], "boot")
                if mode != "wait_menu":
                    self.assertEqual(lines[1].split()[4], "prepare")
                event = lines[-1].split()
                self.assertEqual(event[:5], ["BBTRAIN1", "12", "801111", "0", stage])
                if mode == "few":
                    self.assertEqual(event[-1], "4/5")
                if mode in ("gpu124", "gpu128"):
                    self.check_probe(folder, mode)

    def check_minimum(self, tmp):
        cases = [("5", 5, 5, "done"), ("20", 27, 20, "done"), ("20", 27, 19, "too_few"),
                 ("20", 27, 0, "too_few"), ("2000", 2000, 2000, "done"),
                 ("20", 19, 19, "request_error"), ("4", 20, 19, "request_error"),
                 ("2001", 3000, 3000, "request_error"), ("5a", 20, 19, "request_error"),
                 ("10000", 10000, 10000, "request_error")]
        for i, (minimum, offered, recorded, stage) in enumerate(cases):
            mode = {"done": "minimum_pass", "request_error": "minimum_invalid", "too_few": "minimum_fail"}[stage]
            folder = tmp/f"minimum-{i}"
            folder.mkdir()
            (folder/"task").write_text(f"BBTRAIN1 861234 801111 0 {offered} 76561197960265729 0\n")
            subprocess.run([str(tmp/"job"), mode, minimum, str(offered), str(recorded)], cwd=folder, check=True)
            lines = [line.split() for line in (folder/"events").read_text().splitlines()]
            self.assertEqual(lines[-1][4], stage)
            if stage == "too_few":
                self.assertEqual(lines[-1][6], str(recorded))
                self.assertEqual(lines[-1][-1], f"{recorded}/{minimum}")
            if stage != "done":
                self.assertNotIn("train", [line[4] for line in lines])

    def check_opponent(self, tmp):
        # Even when 49 valid recordings exceed the floor of 40, one mismatched
        # opponent must invalidate the whole job before training.
        cases = [("0", 0, "mirror", "done"),
                 ("35", 35, "opponent_pass", "done"),
                 ("0", 0, "wrong_list", "wrong_opponent"),
                 ("35", 35, "bad_recording_opponent", "wrong_opponent")]
        cases += [("0", 0, "bad_recording_"+fault, "build_error")
                  for fault in ("duplicate", "seat", "self", "foreign", "empty", "unknown", "read", "header")]
        cases += [(arg, 0, "minimum_invalid", "request_error")
                  for arg in ("36", "100", "-1", "+2", "0,5", "x", " 2", "1 ")]
        for i, (opponent, target, mode, expected) in enumerate(cases):
            folder = tmp/f"opponent-{i}"
            folder.mkdir()
            (folder/"task").write_text("BBTRAIN1 861234 801111 0 80 76561197960265729 0\n")
            subprocess.run([str(tmp/"job"), mode, "40", "80", "50", opponent, str(target)],
                           cwd=folder, check=True)
            lines = [line.split() for line in (folder/"events").read_text().splitlines()]
            self.assertEqual(lines[-1][4], expected, opponent)
            if expected == "wrong_opponent":
                self.assertEqual(lines[-1][6], "0" if mode == "wrong_list" else "50")
            if expected != "done":
                self.assertNotIn("train", [line[4] for line in lines])

    def check_invalid_requests(self, tmp):
        valid = b"BBTRAIN1 861234 801111 0 5 76561197960265729 1\n"
        cases = [valid + b"more\n", valid[:-1], valid.replace(b"861234", b"861235"),
                 valid.replace(b"801111", b"-801111"), valid.replace(b" 5 ", b" 4 "),
                 valid.replace(b"76561197960265729", b"18446744073709551616"),
                 valid.replace(b" 1\n", b" 3\n"), valid.replace(b" 5 ", b"\0 5 "), b"A"*200]
        for number, line in enumerate(cases):
            folder = tmp/f"bad-{number}"
            folder.mkdir()
            (folder/"task").write_bytes(line)
            subprocess.run([str(tmp/"job"), "invalid"], cwd=folder, check=True)
            self.assertFalse((folder/"events").exists())
        for mode in ("conflict", "ioerror"):
            folder = tmp/mode
            folder.mkdir()
            (folder/"task").write_bytes(valid)
            if mode == "conflict":
                (folder/"events").write_bytes(b"older")
            subprocess.run([str(tmp/"job"), mode], cwd=folder, check=True)
            self.assertEqual((folder/"events").read_bytes(), b"older" if mode=="conflict" else b"")

    def check_probe(self, folder, mode):
        # Run the exact Python probe with a test module. No hardware claims.
        fake = """
import types,os
version=types.SimpleNamespace(cuda=os.getenv('TEST_RUNTIME'))
class Shape:
    def __matmul__(self, other):return self
    def sum(self):return self
    def backward(self):cuda.backward=True
    def item(self):return True
def ones(*args, **kwargs):
    assert kwargs['device']=='cuda' and kwargs['requires_grad']
    return Shape()
def isfinite(loss):return Shape()
class GRU:
    def __init__(self,*args):pass
    def cuda(self):return self
    def __call__(self,x):return x,None
nn=types.SimpleNamespace(GRU=GRU)
def sync():assert cuda.backward
cuda=types.SimpleNamespace(synchronize=sync,is_available=lambda:bool(os.getenv('TEST_HARDWARE')),
    get_device_name=lambda _: 'Mock GPU',empty_cache=lambda:None)
"""
        (folder/"torch.py").write_text(fake)
        (folder/"sim.py").write_text("import sys; assert sys.argv[1:] == ['bot', '--base-auto', 'base']")
        probe = (folder/"probe").read_text()+"runpy.run_path(sys.argv.pop(1),run_name='__main__')"
        version = "12.8" if mode == "gpu128" else "12.4"
        for installed, hw in ((version, "1"), (version, ""), ("none", "1")):
            env = dict(os.environ, TEST_HARDWARE=hw, TEST_RUNTIME=installed)
            result = subprocess.run([sys.executable, "-B", "-c", probe, "sim.py", "bot", "--base-auto", "base"],
                                    cwd=folder, env=env, capture_output=True, text=True)
            if installed == version and hw:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("BBDEVICE cuda"+mode[-3:]+" Mock GPU", result.stdout)
            else:
                self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
