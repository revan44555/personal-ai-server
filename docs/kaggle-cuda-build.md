# Kaggle CUDA build fix

The Kaggle launcher pulls the latest `main` branch when its first code cell is rerun.

The pinned llama.cpp CUDA build script locates the CUDA Toolkit's Linux driver stub
(`libcuda.so` under a `stubs` directory) and passes that path to CMake as
`CUDA_cuda_driver_LIBRARY`. The script intentionally stops with a diagnostic if
the stub cannot be found; it does not disable CUDA VMM or link against an
unverified driver library.

After updating the notebook checkout, rerun only the first setup cell and then
the **llama.cpp CUDA runtime** cell. Do not use Run All merely to test the build.
A successful GitHub push does not itself verify that a Kaggle GPU build succeeds.
