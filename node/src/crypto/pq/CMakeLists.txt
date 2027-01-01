# Post-quantum signatures: ML-DSA-44 (FIPS 204) and SLH-DSA-SHA2-128s (FIPS 205).
# See UPSTREAM.md. Portable C, no CPU dispatch, no external library.
project(quagentum_pq LANGUAGES C)
add_library(quagentum_pqsig STATIC
  mldsa/mldsa_native.c
  slhdsa/sha2_256.c
  slhdsa/sha2_512.c
  slhdsa/sha3_api.c
  slhdsa/sha3_f1600.c
  slhdsa/slh_dsa.c
  slhdsa/slh_sha2.c
  slhdsa/slh_shake.c
)
target_compile_definitions(quagentum_pqsig PUBLIC MLD_CONFIG_FILE="${CMAKE_CURRENT_SOURCE_DIR}/mldsa_config.h")
target_include_directories(quagentum_pqsig INTERFACE ${CMAKE_CURRENT_SOURCE_DIR})
# Empty unless SANITIZERS is set. Without it, fuzzing sees neither coverage nor memory errors here.
target_link_libraries(quagentum_pqsig PRIVATE sanitize_interface)
target_compile_options(quagentum_pqsig PRIVATE -O3 -fno-strict-aliasing)
set_target_properties(quagentum_pqsig PROPERTIES C_STANDARD 99 POSITION_INDEPENDENT_CODE ON)
