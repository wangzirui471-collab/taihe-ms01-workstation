// Native Windows SDK producer. Private latest-frame file; no Linux dependency.
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <mutex>
#include <thread>
#include "th_driver/th_driver.h"

namespace fs=std::filesystem;
std::atomic<bool> quit(false);
BOOL WINAPI control(DWORD) { quit.store(true); return TRUE; }
#pragma pack(push,1)
struct Header {
    char magic[4];
    uint32_t version,width,height,bytes;
    uint64_t sequence,timestamp,capturedNs;
};
struct Planes {
    uint32_t irBytes,depthBytes,confidenceBytes,flags;
    double depthScaleM;
    uint64_t reserved;
};
#pragma pack(pop)
static_assert(sizeof(Header)==44);
static_assert(sizeof(Planes)==32);

uint32_t captureMask() {
    // SDK delivery guide: unselected fields are empty and avoid their compute.
    // The viewer consumes aligned IR/depth/confidence, never the full cloud.
    const char* cloud=std::getenv("MS01_CAPTURE_POINTCLOUD");
    return OUTPUT_DEPTH | OUTPUT_IR | OUTPUT_CONFIDENCE |
        ((cloud && std::strcmp(cloud,"1")==0)?OUTPUT_POINTCLOUD:OUTPUT_NONE);
}

bool commit(const fs::path& path,const cv::Mat& image,uint64_t sequence,uint64_t timestamp,uint64_t captured,
            const cv::Mat& depth=cv::Mat(),const cv::Mat& confidence=cv::Mat(),double scale=0) {
    const bool hasDepth=!depth.empty() && depth.type()==CV_16UC1 && depth.size()==image.size();
    const bool hasConfidence=!confidence.empty() && confidence.type()==CV_32FC1 && confidence.size()==image.size();
    const bool multi=hasDepth || hasConfidence;
    Planes planes{};
    planes.irBytes=image.cols*image.rows*2;
    planes.depthBytes=hasDepth?planes.irBytes:0;
    planes.confidenceBytes=hasConfidence?image.cols*image.rows*4:0;
    // Both SDK undistortion paths and DP cropping are disabled below. Native
    // ToF depth and IR use their matching grid in this one FrameMsg callback.
    planes.flags=hasDepth?1:0;planes.depthScaleM=scale;
    Header h{};
    std::memcpy(h.magic,"MSIR",4);
    h.version=multi?2:1; h.width=image.cols; h.height=image.rows;
    h.bytes=multi?sizeof(Planes)+planes.irBytes+planes.depthBytes+planes.confidenceBytes:planes.irBytes;
    h.sequence=sequence; h.timestamp=timestamp; h.capturedNs=captured;
    fs::path temporary=path; temporary+=L".next";
    std::ofstream file(temporary,std::ios::binary|std::ios::trunc);
    file.write(reinterpret_cast<const char*>(&h),sizeof(h));
    if(multi) file.write(reinterpret_cast<const char*>(&planes),sizeof(planes));
    for(int y=0;y<image.rows;++y)
        file.write(reinterpret_cast<const char*>(image.ptr(y)),image.cols*2);
    if(hasDepth) for(int y=0;y<depth.rows;++y)
        file.write(reinterpret_cast<const char*>(depth.ptr(y)),depth.cols*2);
    if(hasConfidence) for(int y=0;y<confidence.rows;++y)
        file.write(reinterpret_cast<const char*>(confidence.ptr(y)),confidence.cols*4);
    file.close();
    if(!file) return false;
    // A Python reader may briefly hold the previous file open on Windows.
    for(int attempt=0;attempt<15;++attempt) {
        if(MoveFileExW(temporary.c_str(),path.c_str(),MOVEFILE_REPLACE_EXISTING)) return true;
        DWORD error=GetLastError();
        if(error!=ERROR_SHARING_VIOLATION && error!=ERROR_ACCESS_DENIED) return false;
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
    return false;
}

int main(int argc,char** argv) {
    if(argc==2 && std::string(argv[1])=="--self-test-mask") {
        std::cout<<captureMask()<<std::endl;return 0;
    }
    if(argc==3 && std::string(argv[1])=="--self-test-v2") {
        cv::Mat ir(480,640,CV_16UC1,cv::Scalar(256));
        cv::Mat depth(480,640,CV_16UC1,cv::Scalar(1500));
        cv::Mat confidence(480,640,CV_32FC1,cv::Scalar(123));
        return commit(fs::path(argv[2]),ir,7,1234567,1,depth,confidence,.001)?0:5;
    }
    if(argc==3 && std::string(argv[1])=="--self-test") {
        cv::Mat image(480,640,CV_16UC1);
        for(int y=0;y<480;++y) for(int x=0;x<640;++x)
            image.at<uint16_t>(y,x)=static_cast<uint16_t>((y*640+x)%65535);
        return commit(fs::path(argv[2]),image,7,1234567,1)?0:5;
    }
    if(argc<5 || argc>8) {
        std::cerr<<"Usage: capture CONFIG FRAME STOP_FILE PARENT_PID [SECONDS] [DEPTH_SCALE_M] [REQUEST_FPS]\n"; return 2;
    }
    const double depthScale=argc>=7?std::stod(argv[6]):0;
    const int requestFps=argc==8?std::stoi(argv[7]):0;
    if(requestFps!=0 && requestFps!=10 && requestFps!=15 && requestFps!=30) return 2;
    if(!std::isfinite(depthScale) || depthScale<0 || depthScale>1) return 2;
    const fs::path target(argv[2]),stop(argv[3]);
    const DWORD parentPid=static_cast<DWORD>(std::stoul(argv[4]));
    HANDLE parent=parentPid?OpenProcess(SYNCHRONIZE,FALSE,parentPid):nullptr;
    if(parentPid && !parent) { std::cerr<<"Parent process unavailable\n"; return 7; }
    SetConsoleCtrlHandler(control,TRUE);
    fs::create_directories(target.parent_path());
    std::mutex mutex;
    std::condition_variable ready;
    cv::Mat latest,latestDepth,latestConfidence;
    uint64_t sequence=0,timestamp=0,captured=0;
    std::atomic<unsigned> callbacks(0);
    THDriver driver;
    driver.regDepthFrameCallback([]{return std::make_shared<FrameMsg>();},
        [&](std::shared_ptr<FrameMsg> frame) {
            const unsigned ordinal=callbacks.fetch_add(1);
            if(ordinal<3 && frame) {
                std::cout<<"CALLBACK ir="<<frame->ir.cols<<"x"<<frame->ir.rows<<" type="<<frame->ir.type()
                         <<" depth="<<frame->depth.cols<<"x"<<frame->depth.rows<<" type="<<frame->depth.type()
                         <<" confidence="<<frame->confidence.cols<<"x"<<frame->confidence.rows<<" type="<<frame->confidence.type()<<std::endl;
                if(!frame->depth.empty()) {
                    double low,high;cv::minMaxLoc(frame->depth,&low,&high);
                    std::cout<<"SDK_DEPTH_RANGE "<<low<<" "<<high<<std::endl;
                }
                if(frame->point_cloud) {
                    auto& cloud=*frame->point_cloud;
                    std::cout<<"SDK_CLOUD grid="<<cloud.width<<"x"<<cloud.height<<" w_size="<<cloud.w_size<<" points="<<cloud.size()<<std::endl;
                    if(cloud.size()==static_cast<size_t>(frame->ir.rows*frame->ir.cols)
                       && frame->depth.type()==CV_16UC1 && frame->depth.size()==frame->ir.size()) {
                        unsigned printed=0;
                        for(int y=frame->ir.rows/5;y<frame->ir.rows && printed<6;y+=frame->ir.rows/5)
                            for(int x=frame->ir.cols/5;x<frame->ir.cols && printed<6;x+=frame->ir.cols/5) {
                                const auto& point=cloud.points[y*frame->ir.cols+x];
                                auto d=frame->depth.at<uint16_t>(y,x);
                                if(d && std::isfinite(point.z) && point.z!=0) {
                                    std::cout<<"SDK_DEPTH_CLOUD_SAMPLE "<<x<<" "<<y<<" raw="<<d
                                             <<" xyz="<<point.x<<","<<point.y<<","<<point.z<<std::endl;++printed;
                                }
                            }
                    }
                }
            }
            if(!frame || frame->ir.empty() || frame->ir.type()!=CV_16UC1) return;
            std::lock_guard<std::mutex> lock(mutex);
            latest=frame->ir.clone();
            latestDepth=frame->depth.clone();
            latestConfidence.release();
            if(!frame->confidence.empty() && frame->confidence.channels()==1 && frame->confidence.size()==frame->ir.size())
                frame->confidence.convertTo(latestConfidence,CV_32FC1);
            ++sequence; timestamp=frame->timestamp;
            captured=std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now().time_since_epoch()).count();
            ready.notify_one();
        });
    // Keep the SDK depth path enabled with IR. Cloud generation is optional
    // diagnostics, rather than a per-frame cost of the 2D skeleton viewer.
    driver.setOutputMask(captureMask());
    std::cout<<"CAPTURE_OUTPUT_MASK "<<captureMask()<<std::endl;
    driver.setModeFromProduct(true);
    PointCloudGeneratorConfig pc;
    DepthProcessorConfig depth;
    depth.filter_level=0;
    depth.imageUndistort=false;pc.imageUndistort=false;pc.isSetDP=false;
    if(!driver.init(argv[1],pc,depth)) { std::cerr<<"Camera initialization failed\n"; return 3; }
    if(requestFps) {
        // Signature documented by the supplied ms01_sdk.h; use the export in
        // this already-open driver, never initialize a second USB context.
        using SetFps=int(__cdecl*)(uint16_t);
        auto setFps=reinterpret_cast<SetFps>(GetProcAddress(GetModuleHandleW(L"th_driver_lib.dll"),"ms01_set_fps"));
        int status=setFps?setFps(static_cast<uint16_t>(requestFps)):-100;
        std::cout<<"FRAME_RATE_REQUEST requested="<<requestFps<<" status="<<status<<std::endl;
        if(status!=0){std::cerr<<"Camera frame-rate request failed\n";return 8;}
    }
    if(!driver.start()) { std::cerr<<"Camera streaming failed\n"; return 4; }
    std::cout<<"NATIVE_LIVE_STARTED frequency="<<driver.detectFrequency()<<std::endl;
    auto started=std::chrono::steady_clock::now();
    double seconds=argc>=6?std::stod(argv[5]):0;
    uint64_t written=0;
    int writeFailures=0,status=0;
    while(!quit.load()) {
        if(fs::exists(stop) || (parent && WaitForSingleObject(parent,0)==WAIT_OBJECT_0)) break;
        double elapsed=std::chrono::duration<double>(std::chrono::steady_clock::now()-started).count();
        if(seconds>0 && elapsed>=seconds) break;
        cv::Mat image,depthImage,confidenceImage;
        uint64_t seq,stamp,when;
        {
            std::unique_lock<std::mutex> lock(mutex);
            ready.wait_for(lock,std::chrono::milliseconds(250),[&]{return sequence>written || quit.load();});
            if(sequence==written) continue;
            image=latest; seq=sequence; stamp=timestamp; when=captured;
            depthImage=latestDepth;confidenceImage=latestConfidence;
        }
        if(commit(target,image,seq,stamp,when,depthImage,confidenceImage,depthScale)) { written=seq; writeFailures=0; }
        else if(++writeFailures>30) { std::cerr<<"Repeated frame output failure\n"; status=5; break; }
        if(written && written%300==0) std::cout<<"IR_FRAME "<<written<<" "<<image.cols<<"x"<<image.rows<<std::endl;
    }
    driver.stop();
    std::error_code error;
    fs::remove(target,error);
    fs::path temporary=target; temporary+=L".next";
    fs::remove(temporary,error);
    fs::remove(stop,error);
    if(parent) CloseHandle(parent);
    std::cout<<"NATIVE_LIVE_STOPPED frames="<<written<<std::endl;
    return status;
}
