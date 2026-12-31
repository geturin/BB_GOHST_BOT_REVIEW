"""Read CUDA driver capabilities through NVIDIA's installed driver, without requiring a toolkit."""
import ctypes as C
import os

SIZES={'cpu':'CPU 版约 260 MB。','cuda124':'CUDA 12.4 版约 2.7 GB。','cuda128':'CUDA 12.8 版约 3.6 GB。'}

def query():
    if os.name!='nt':return []
    try:
        api=C.WinDLL('nvcuda.dll',winmode=0x800)
        count=C.c_int();version=C.c_int()
        if api.cuInit(0) or api.cuDeviceGetCount(C.byref(count)) or api.cuDriverGetVersion(C.byref(version)):return []
        rows=[]
        for i in range(min(count.value,64)):
            d=C.c_int();major=C.c_int();minor=C.c_int();mem=C.c_size_t();name=C.create_string_buffer(256)
            if api.cuDeviceGet(C.byref(d),i) or api.cuDeviceGetName(name,len(name),d):continue
            if api.cuDeviceComputeCapability(C.byref(major),C.byref(minor),d):continue
            api.cuDeviceTotalMem_v2(C.byref(mem),d)
            v=version.value
            rows.append(dict(name=name.value.decode('utf8',errors='replace'),index=i,mem=round(mem.value/(1<<30),1),
                    capability=10*major.value+minor.value,api=v,version=f'{v//1000}.{v%1000//10}'))
        return rows
    except (AttributeError,OSError,ValueError):return []

def choice(rows):
    # Recommend the largest compatible local GPU. A real torch operation still
    # checks the device in the training process before starting any epochs.
    variants=[]
    for g in rows:
        cc,v=g['capability'],g['api']
        if cc>=120 and v>=12080:variants.append((g,'cuda128'))
        elif 70<=cc<100 and v>=12040:variants.append((g,'cuda124'))
        elif 100<=cc<120 and v>=12080:variants.append((g,'cuda128'))
    gpu,mode=max(variants,key=lambda t:(t[0]['mem'],t[0]['capability']),default=(rows[0] if rows else None,'cpu'))
    devices=[('cpu','CPU 处理器')]
    if mode!='cpu':devices.insert(0,(mode,'NVIDIA GPU   /   CUDA '+('12.8' if mode=='cuda128' else '12.4')))
    return dict(gpu=gpu,devices=devices,preferred=mode,sizes=SIZES)
