# Machine environment for TIGRESS-classic builds and jobs on NASA HECC Athena (Turin nodes).
#
# The toolchains, module stacks and complete compiler flags are those benchmarked for
# TIGRESS-NCR (../../tigress_ncr/athena/env.sh, README.md there); the same code base and
# build options apply here, so this file reuses them instead of keeping a copy that could
# drift. Note MPI_CXX=CC: build_tigress.sh writes it over configure.py's "CXX := mpicxx".
#
#   source env.sh
#   load_toolchain <toolchain>   # loads modules, sets CXX_PRESET, TC_CXXFLAGS and MPI_CXX

source "$(dirname "${BASH_SOURCE[0]}")/../../tigress_ncr/athena/env.sh"
