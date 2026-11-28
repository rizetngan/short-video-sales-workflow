# Third-party notices

The project license applies only to first-party code for which the project has redistribution rights. The bundled dependency wheels remain under their own licenses.

| Dependency | Version | License / source |
| --- | --- | --- |
| aliyun-python-sdk-core | 2.16.0 | Apache-2.0; [PyPI](https://pypi.org/project/aliyun-python-sdk-core/2.16.0/) |
| antlr4-python3-runtime | 4.9.3 | BSD-3-Clause; [upstream](https://github.com/antlr/antlr4/tree/4.9.3) |
| crcmod | 1.7 | MIT; [PyPI](https://pypi.org/project/crcmod/1.7/) |
| jieba | 0.42.1 | MIT; [upstream](https://github.com/fxsjy/jieba/tree/v0.42.1) |
| oss2 | 2.19.1 | MIT; [PyPI](https://pypi.org/project/oss2/2.19.1/) |

See third_party/licenses/ and wheelhouse/sensevoice-cp311-win_amd64/manifest.json for retained notices and artifact SHA-256 provenance.

The project integrates [SenseVoice](https://github.com/QwenAudio/SenseVoice), [FunASR](https://github.com/modelscope/FunASR), [FFmpeg](https://ffmpeg.org/legal.html), [audio-separator](https://github.com/nomadkaraoke/python-audio-separator), Python, PyTorch and Codex CLI. Model files and runtime binaries are not committed. SenseVoiceSmall weights are subject to the [FunASR model license](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE); BGM model terms apply independently. Models, FFmpeg binaries and Python runtime are obtained separately; their upstream terms remain applicable.
