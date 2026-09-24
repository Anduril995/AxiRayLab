import pytest

from axiraylab.runtime import Binary, RuntimePolicy, verified_path


def test_candidates_are_not_load_success():
    hw={'cpu_avx2':True,'ram_available_gib':40.,'gpus':[{'free_gib':22}]}
    binaries=(Binary(path='cuda.exe',sha256='a'*64,backend='CUDA',qualified=True),
              Binary(path='cpu.exe',sha256='b'*64,backend='CPU'))
    result=RuntimePolicy.candidates(hw,binaries)
    assert result[0][0].backend=='CUDA'
    assert result[-1][0].backend=='CPU'
    assert len(result)<=4
    hw['ram_available_gib']=4.
    assert RuntimePolicy.candidates(hw,binaries)==[]


def test_hash_and_path_rejected(tmp_path):
    (tmp_path/'model.gguf').write_bytes(b'not a model')
    with pytest.raises(ValueError):
        verified_path(tmp_path,'model.gguf','a'*64)
    with pytest.raises(ValueError):
        verified_path(tmp_path,'../model.gguf','a'*64)
