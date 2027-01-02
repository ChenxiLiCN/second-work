cmake_minimum_required(VERSION 3.20)

project(hinscan_index_research LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(BUILD_PSCAN_BASELINE "Build the unmodified upstream pSCAN baseline" ON)

# Independent majority-group path: old query targets and PSCAN stay unchanged.
add_library(majority_index src/index/MajorityIndex.cpp)
target_include_directories(majority_index PUBLIC src)
target_link_libraries(majority_index PUBLIC hin_io)
add_library(layered_completion src/scan/LayeredCompletion.cpp)
target_include_directories(layered_completion PUBLIC src)
target_link_libraries(layered_completion PUBLIC majority_index pscan_on_fli_core)
add_executable(mgi_build_index src/tools/mgi_build_index.cpp)
target_link_libraries(mgi_build_index PRIVATE majority_index)
add_executable(mgi_query_index src/tools/mgi_query_index.cpp)
target_link_libraries(mgi_query_index PRIVATE layered_completion)
add_executable(verify_majority_index src/tools/verify_majority_index.cpp)
target_link_libraries(verify_majority_index PRIVATE majority_index)
add_executable(verify_selected_factor src/tools/verify_selected_factor.cpp)
target_link_libraries(verify_selected_factor PRIVATE fli_index)
set_target_properties(mgi_build_index mgi_query_index verify_majority_index verify_selected_factor
    PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
foreach(target majority_index layered_completion)
    if(MSVC)
        target_compile_options(${target} PRIVATE /O2 /W4)
    else()
        target_compile_options(${target} PRIVATE -O3 -Wall -Wextra -Wpedantic)
    endif()
endforeach()

add_library(hin_io
    src/hin/HinGraph.cpp
)
target_include_directories(hin_io PUBLIC src)

# Isolated relation-only diagnostic, not linked into production queries.
add_executable(diagnose_containment src/tools/diagnose_containment.cpp
    src/index/RelationContainmentForest.cpp)
target_link_libraries(diagnose_containment PRIVATE hin_io)
set_target_properties(diagnose_containment PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
if(MSVC)
    target_compile_options(diagnose_containment PRIVATE /O2 /W4)
else()
    target_compile_options(diagnose_containment PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()

if(MSVC)
    target_compile_options(hin_io PRIVATE /O2 /W4)
else()
    target_compile_options(hin_io PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()

add_library(fli_index
    src/index/BudgetedEquivalenceIndex.cpp
    src/index/BudgetedSimilarityIndex.cpp
    src/index/FactorIndex.cpp
    src/index/FingerprintNeighborhoodIndex.cpp
    src/index/UniversalPathIndex.cpp
    src/index/EquivalenceIndex.cpp
    src/index/SimilarityCertificateIndex.cpp
    src/index/SelectiveEquivalenceIndex.cpp
)
target_include_directories(fli_index PUBLIC src)
target_link_libraries(fli_index PUBLIC hin_io)

if(MSVC)
    target_compile_options(fli_index PRIVATE /O2 /W4)
else()
    target_compile_options(fli_index PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()

add_library(fli_scan_core
    src/scan/FliScan.cpp
)
target_include_directories(fli_scan_core PUBLIC src)
target_link_libraries(fli_scan_core PUBLIC fli_index)

if(MSVC)
    target_compile_options(fli_scan_core PRIVATE /O2 /W4)
else()
    target_compile_options(fli_scan_core PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()

add_library(pscan_on_fli_core
    src/scan/AnchorFilter.cpp
    src/scan/OrderedScan.cpp
    src/scan/OwnerSelection.cpp
    src/scan/NeighborhoodMask.cpp
    src/scan/PscanOnFli.cpp
    src/scan/ExactNeighborhoodCache.cpp
    src/scan/RegionCompletion.cpp
)
target_include_directories(pscan_on_fli_core PUBLIC src)
target_link_libraries(pscan_on_fli_core PUBLIC fli_index)

if(MSVC)
    target_compile_options(pscan_on_fli_core PRIVATE /O2 /W4)
else()
    target_compile_options(pscan_on_fli_core PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()

add_executable(hin_materialize
    src/tools/hin_materialize.cpp
)

# Diagnostic-only build. Release query targets do not compile the timers in.
add_library(pscan_profile_core src/scan/PscanOnFli.cpp src/scan/ExactNeighborhoodCache.cpp src/scan/AnchorFilter.cpp)
target_include_directories(pscan_profile_core PUBLIC src)
target_link_libraries(pscan_profile_core PUBLIC fli_index)
target_compile_definitions(pscan_profile_core PUBLIC HINSCAN_QUERY_PROFILE=1)
if(MSVC)
    target_compile_options(pscan_profile_core PRIVATE /O2 /W4)
else()
    target_compile_options(pscan_profile_core PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()
add_executable(bri_profile_v14 src/tools/bri_query_index.cpp)
target_compile_definitions(bri_profile_v14 PRIVATE HINSCAN_BLOCK_MODE=6)
target_link_libraries(bri_profile_v14 PRIVATE pscan_profile_core)
set_target_properties(bri_profile_v14 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_library(pscan_profile_control_core src/scan/PscanOnFli.cpp src/scan/ExactNeighborhoodCache.cpp src/scan/AnchorFilter.cpp)
target_include_directories(pscan_profile_control_core PUBLIC src)
target_link_libraries(pscan_profile_control_core PUBLIC fli_index)
target_compile_definitions(pscan_profile_control_core PUBLIC HINSCAN_QUERY_PROFILE=2)
if(MSVC)
    target_compile_options(pscan_profile_control_core PRIVATE /O2 /W4)
else()
    target_compile_options(pscan_profile_control_core PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()
add_executable(bri_profile_control_v14 src/tools/bri_query_index.cpp)
target_compile_definitions(bri_profile_control_v14 PRIVATE HINSCAN_BLOCK_MODE=6)
target_link_libraries(bri_profile_control_v14 PRIVATE pscan_profile_control_core)
set_target_properties(bri_profile_control_v14 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
target_link_libraries(hin_materialize PRIVATE hin_io)
set_target_properties(hin_materialize PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(bri_build_index
    src/tools/bri_build_index.cpp
)
add_executable(bri_query_index src/tools/bri_query_index.cpp)
add_executable(bri_build_measured src/tools/bri_build_index.cpp)
target_compile_definitions(bri_build_measured PRIVATE HINSCAN_MEASURE_BUILD=1)
target_link_libraries(bri_build_measured PRIVATE hin_io)
set_target_properties(bri_build_measured PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(bri_build_core_index src/tools/bri_build_index.cpp)
target_compile_definitions(bri_build_core_index PRIVATE HINSCAN_BUILD_ROUNDTRIP=1)
target_link_libraries(bri_build_core_index PRIVATE hin_io)
add_executable(bri_query_core_connectivity src/tools/bri_query_index.cpp)
target_compile_definitions(bri_query_core_connectivity PRIVATE HINSCAN_BLOCK_MODE=9)
target_link_libraries(bri_query_core_connectivity PRIVATE pscan_on_fli_core)
add_executable(bri_query_core_reverse_witness src/tools/bri_query_index.cpp)
target_compile_definitions(bri_query_core_reverse_witness PRIVATE HINSCAN_BLOCK_MODE=9 HINSCAN_REVERSE_WITNESS=1)
target_link_libraries(bri_query_core_reverse_witness PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_core_reverse_witness PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(bri_query_core_witness_prefix src/tools/bri_query_index.cpp)
target_compile_definitions(bri_query_core_witness_prefix PRIVATE HINSCAN_BLOCK_MODE=9 HINSCAN_WITNESS_PREFIX=1)
target_link_libraries(bri_query_core_witness_prefix PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_core_witness_prefix PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
function(add_ordered_query variant bounds)
    set(target bri_query_ordered_${variant})
    add_executable(${target} src/tools/bri_query_index.cpp)
    if(ARGC GREATER 2)
        target_compile_definitions(${target} PRIVATE HINSCAN_ORDERED_MASK=${ARGV2})
    endif()
    target_compile_definitions(${target} PRIVATE HINSCAN_BLOCK_MODE=9 HINSCAN_WITNESS_PREFIX=1
        HINSCAN_ORDERED_BOUNDS=${bounds} HINSCAN_ORDERED_NAME="ordered_${variant}")
    target_link_libraries(${target} PRIVATE pscan_on_fli_core)
    set_target_properties(${target} PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
endfunction()
add_ordered_query(v2 None)
add_ordered_query(v3a1 LargestPosting)
add_ordered_query(v3a2 Disjoint)
add_ordered_query(v3a4s Shared)
add_ordered_query(v3a4d Duplicate)
add_ordered_query(v3a5_64 Duplicate Fixed64)
add_ordered_query(v3a5_256 Duplicate Fixed256)
add_ordered_query(v3a5_1024 Duplicate Fixed1024)
add_ordered_query(v3slim Slim Fixed1024)
add_ordered_query(v3a6a Duplicate Adaptive)
add_ordered_query(v3a6b Duplicate Partition)
add_ordered_query(v3a7cut EarlyCut Fixed1024)
add_ordered_query(a5_components Duplicate Fixed1024)
target_compile_definitions(bri_query_ordered_a5_components PRIVATE HINSCAN_A5_COMPONENTS=1)
add_executable(diagnose_v3a7 src/tools/diagnose_v3a7.cpp)
get_target_property(a8_core_sources pscan_on_fli_core SOURCES)
add_executable(diagnose_v3a8 EXCLUDE_FROM_ALL src/tools/diagnose_v3a8.cpp ${a8_core_sources})
target_include_directories(diagnose_v3a8 PRIVATE src)
target_compile_definitions(diagnose_v3a8 PRIVATE HINSCAN_A8_AUDIT=1)
target_link_libraries(diagnose_v3a8 PRIVATE fli_index)
set_target_properties(diagnose_v3a8 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
# Private cache hooks for A9 are compiled only into this diagnostic executable.
get_target_property(a9_core_sources pscan_on_fli_core SOURCES)
add_executable(diagnose_v3a9 EXCLUDE_FROM_ALL src/tools/diagnose_v3a9.cpp
               src/scan/OverlapAudit.cpp ${a9_core_sources})
target_include_directories(diagnose_v3a9 PRIVATE src)
target_compile_definitions(diagnose_v3a9 PRIVATE HINSCAN_A9_AUDIT=1)
target_link_libraries(diagnose_v3a9 PRIVATE fli_index)
set_target_properties(diagnose_v3a9 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
# Compile the qualification hook only into this isolated diagnostic.
get_target_property(a10_core_sources pscan_on_fli_core SOURCES)
add_executable(diagnose_v3a10 EXCLUDE_FROM_ALL src/tools/diagnose_v3a10.cpp ${a10_core_sources})
target_include_directories(diagnose_v3a10 PRIVATE src)
target_compile_definitions(diagnose_v3a10 PRIVATE HINSCAN_A10_AUDIT=1)
target_link_libraries(diagnose_v3a10 PRIVATE fli_index)
set_target_properties(diagnose_v3a10 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
get_target_property(a11_core_sources pscan_on_fli_core SOURCES)
add_executable(diagnose_v3a11 EXCLUDE_FROM_ALL src/tools/diagnose_v3a11.cpp ${a11_core_sources})
target_include_directories(diagnose_v3a11 PRIVATE src)
target_compile_definitions(diagnose_v3a11 PRIVATE HINSCAN_A11_AUDIT=1)
target_link_libraries(diagnose_v3a11 PRIVATE fli_index)
set_target_properties(diagnose_v3a11 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
get_target_property(a12_core_sources pscan_on_fli_core SOURCES)
add_executable(diagnose_v3a12 EXCLUDE_FROM_ALL src/tools/diagnose_v3a12.cpp ${a12_core_sources})
target_include_directories(diagnose_v3a12 PRIVATE src)
target_compile_definitions(diagnose_v3a12 PRIVATE HINSCAN_A11_AUDIT=1 HINSCAN_A12_AUDIT=1)
target_link_libraries(diagnose_v3a12 PRIVATE fli_index)
set_target_properties(diagnose_v3a12 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(diagnose_v3a13 EXCLUDE_FROM_ALL src/tools/diagnose_v3a13.cpp)
target_link_libraries(diagnose_v3a13 PRIVATE fli_index)
set_target_properties(diagnose_v3a13 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(a13 EXCLUDE_FROM_ALL src/tools/a13.cpp src/index/A13Certificate.cpp)
target_link_libraries(a13 PRIVATE pscan_on_fli_core)
set_target_properties(a13 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(diagnose_v3a15 EXCLUDE_FROM_ALL src/tools/diagnose_v3a15.cpp src/index/A13Certificate.cpp)
target_link_libraries(diagnose_v3a15 PRIVATE pscan_on_fli_core)
set_target_properties(diagnose_v3a15 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(diagnose_a15_cross EXCLUDE_FROM_ALL src/tools/diagnose_a15_cross.cpp src/index/A13Certificate.cpp)
target_link_libraries(diagnose_a15_cross PRIVATE pscan_on_fli_core)
set_target_properties(diagnose_a15_cross PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(diagnose_a16_reuse EXCLUDE_FROM_ALL src/tools/diagnose_a16_reuse.cpp)
target_link_libraries(diagnose_a16_reuse PRIVATE fli_index)
set_target_properties(diagnose_a16_reuse PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
target_link_libraries(diagnose_v3a7 PRIVATE pscan_on_fli_core)
set_target_properties(diagnose_v3a7 PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(bri_query_core_witness_reuse src/tools/bri_query_index.cpp)
target_compile_definitions(bri_query_core_witness_reuse PRIVATE
    HINSCAN_BLOCK_MODE=9 HINSCAN_WITNESS_PREFIX=1 HINSCAN_WITNESS_REUSE=1)
target_link_libraries(bri_query_core_witness_reuse PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_core_witness_reuse PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(bri_query_regions src/tools/bri_query_regions.cpp)
add_executable(bri_query_core_single_pass src/tools/bri_query_index.cpp)
add_executable(bri_query_core_lean src/tools/bri_query_index.cpp)
add_executable(bri_query_core_anchor src/tools/bri_query_index.cpp)
add_executable(bri_query_core_resumable src/tools/bri_query_index.cpp)
target_compile_definitions(bri_query_core_resumable PRIVATE HINSCAN_BLOCK_MODE=13)
target_link_libraries(bri_query_core_resumable PRIVATE pscan_on_fli_core)
add_executable(verify_resumable_cache src/tools/verify_anchor_filter.cpp)
target_compile_definitions(verify_resumable_cache PRIVATE HINSCAN_VERIFY_RESUMABLE=1)
target_link_libraries(verify_resumable_cache PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_core_resumable verify_resumable_cache PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_library(pscan_shared_group_core src/scan/PscanOnFli.cpp src/scan/ExactNeighborhoodCache.cpp
    src/scan/AnchorFilter.cpp src/scan/SharedGroupDiagnostics.cpp)
target_include_directories(pscan_shared_group_core PUBLIC src)
target_link_libraries(pscan_shared_group_core PUBLIC fli_index)
target_compile_definitions(pscan_shared_group_core PUBLIC HINSCAN_SHARED_GROUPS=1)
if(MSVC)
    target_compile_options(pscan_shared_group_core PRIVATE /O2 /W4)
else()
    target_compile_options(pscan_shared_group_core PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()
add_executable(bri_diagnose_shared_groups src/tools/bri_query_index.cpp)
target_compile_definitions(bri_diagnose_shared_groups PRIVATE HINSCAN_BLOCK_MODE=11)
target_link_libraries(bri_diagnose_shared_groups PRIVATE pscan_shared_group_core)
add_executable(verify_shared_groups src/tools/verify_anchor_filter.cpp)
target_link_libraries(verify_shared_groups PRIVATE pscan_shared_group_core)
set_target_properties(bri_diagnose_shared_groups verify_shared_groups PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_library(pscan_hotspot_core src/scan/PscanOnFli.cpp src/scan/ExactNeighborhoodCache.cpp
    src/scan/AnchorFilter.cpp src/scan/HotspotDiagnostics.cpp)
target_include_directories(pscan_hotspot_core PUBLIC src)
target_link_libraries(pscan_hotspot_core PUBLIC fli_index)
target_compile_definitions(pscan_hotspot_core PUBLIC HINSCAN_HOTSPOTS=1)
if(MSVC)
    target_compile_options(pscan_hotspot_core PRIVATE /O2 /W4)
else()
    target_compile_options(pscan_hotspot_core PRIVATE -O3 -Wall -Wextra -Wpedantic)
endif()
add_executable(bri_diagnose_hotspots src/tools/bri_query_index.cpp)
target_compile_definitions(bri_diagnose_hotspots PRIVATE HINSCAN_BLOCK_MODE=11)
target_link_libraries(bri_diagnose_hotspots PRIVATE pscan_hotspot_core)
add_executable(verify_hotspot_diagnostics src/tools/verify_anchor_filter.cpp)
target_link_libraries(verify_hotspot_diagnostics PRIVATE pscan_hotspot_core)
set_target_properties(bri_diagnose_hotspots verify_hotspot_diagnostics PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
target_compile_definitions(bri_query_core_anchor PRIVATE HINSCAN_BLOCK_MODE=12)
target_link_libraries(bri_query_core_anchor PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_core_anchor PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
add_executable(verify_anchor_filter src/tools/verify_anchor_filter.cpp)
target_link_libraries(verify_anchor_filter PRIVATE pscan_on_fli_core)
set_target_properties(verify_anchor_filter PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
target_compile_definitions(bri_query_core_lean PRIVATE HINSCAN_BLOCK_MODE=11)
target_link_libraries(bri_query_core_lean PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_core_lean PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
target_compile_definitions(bri_query_core_single_pass PRIVATE HINSCAN_BLOCK_MODE=10)
target_link_libraries(bri_query_core_single_pass PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_core_single_pass PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
target_link_libraries(bri_query_regions PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_regions PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
foreach(group IN ITEMS 1 2)
    add_executable(bri_profile_core_p${group} src/tools/bri_query_index.cpp)
    target_compile_definitions(bri_profile_core_p${group} PRIVATE HINSCAN_BLOCK_MODE=9)
    if(group EQUAL 1)
        target_link_libraries(bri_profile_core_p${group} PRIVATE pscan_profile_core)
    else()
        target_link_libraries(bri_profile_core_p${group} PRIVATE pscan_profile_control_core)
    endif()
    set_target_properties(bri_profile_core_p${group} PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
endforeach()
set_target_properties(bri_build_core_index bri_query_core_connectivity
    PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
foreach(block_variant IN ITEMS bri_query_block_seed bri_query_blocks bri_query_witness_bounds bri_query_adaptive_bounds bri_query_witness_bitmaps bri_query_witness_exclusion)
    add_executable(${block_variant} src/tools/bri_query_index.cpp)
    target_link_libraries(${block_variant} PRIVATE pscan_on_fli_core)
    set_target_properties(${block_variant} PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
endforeach()
target_compile_definitions(bri_query_block_seed PRIVATE HINSCAN_BLOCK_MODE=1)
target_compile_definitions(bri_query_blocks PRIVATE HINSCAN_BLOCK_MODE=2)
target_compile_definitions(bri_query_witness_bounds PRIVATE HINSCAN_BLOCK_MODE=3)
target_compile_definitions(bri_query_adaptive_bounds PRIVATE HINSCAN_BLOCK_MODE=4)
target_compile_definitions(bri_query_witness_bitmaps PRIVATE HINSCAN_BLOCK_MODE=5)
target_compile_definitions(bri_query_witness_exclusion PRIVATE HINSCAN_BLOCK_MODE=6)
# Corrected experiments: all three policies retain lazy neighborhood activation.
# The old bri_ablation_* targets below are retained only for reproducibility.
foreach(cache_mib IN ITEMS 32 256 1024)
    foreach(policy IN ITEMS pressure off always)
        if(policy STREQUAL "pressure")
            set(policy_mode 6)
        elseif(policy STREQUAL "off")
            set(policy_mode 7)
        else()
            set(policy_mode 8)
        endif()
        foreach(profile_group IN ITEMS 0 1 2)
            set(target bri_isolated_${policy}_${cache_mib}_p${profile_group})
            add_executable(${target} src/tools/bri_query_index.cpp)
            target_compile_definitions(${target} PRIVATE HINSCAN_BLOCK_MODE=${policy_mode} HINSCAN_CACHE_MIB=${cache_mib})
            if(profile_group EQUAL 0)
                target_link_libraries(${target} PRIVATE pscan_on_fli_core)
            elseif(profile_group EQUAL 1)
                target_link_libraries(${target} PRIVATE pscan_profile_core)
            else()
                target_link_libraries(${target} PRIVATE pscan_profile_control_core)
            endif()
            set_target_properties(${target} PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
        endforeach()
    endforeach()
endforeach()
# Experiment-only executables; normal query inputs and defaults stay unchanged.
foreach(cache_mib IN ITEMS 32 256 1024)
    foreach(bounds IN ITEMS on off)
        set(ablation_target bri_ablation_${bounds}_${cache_mib})
        add_executable(${ablation_target} src/tools/bri_query_index.cpp)
        if(bounds STREQUAL "on")
            target_compile_definitions(${ablation_target} PRIVATE HINSCAN_BLOCK_MODE=6)
        else()
            target_compile_definitions(${ablation_target} PRIVATE HINSCAN_BLOCK_MODE=2)
        endif()
        target_compile_definitions(${ablation_target} PRIVATE HINSCAN_CACHE_MIB=${cache_mib})
        target_link_libraries(${ablation_target} PRIVATE pscan_on_fli_core)
        set_target_properties(${ablation_target} PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
    endforeach()
endforeach()
target_link_libraries(bri_query_index PRIVATE pscan_on_fli_core)
set_target_properties(bri_query_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
target_link_libraries(bri_build_index PRIVATE hin_io)
set_target_properties(bri_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(fli_verify
    src/tools/fli_verify.cpp
)
target_link_libraries(fli_verify PRIVATE fli_index)
set_target_properties(fli_verify PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(fli_scan
    src/tools/fli_scan.cpp
)
target_link_libraries(fli_scan PRIVATE fli_scan_core)
set_target_properties(fli_scan PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(fli_build_index
    src/tools/fli_build_index.cpp
)
target_link_libraries(fli_build_index PRIVATE fli_index)
set_target_properties(fli_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(fni_build_index
    src/tools/fni_build_index.cpp
)

add_executable(bsi_build_index
    src/tools/bsi_build_index.cpp
)

add_executable(beqi_build_index
    src/tools/beqi_build_index.cpp
)
target_link_libraries(beqi_build_index PRIVATE pscan_on_fli_core)
set_target_properties(beqi_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(pscan_on_beqi
    src/tools/pscan_on_beqi.cpp
)
target_link_libraries(pscan_on_beqi PRIVATE pscan_on_fli_core)
set_target_properties(pscan_on_beqi PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
target_link_libraries(bsi_build_index PRIVATE fli_index)
set_target_properties(bsi_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
target_link_libraries(fni_build_index PRIVATE fli_index)
set_target_properties(fni_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(fli_query_index
    src/tools/fli_query_index.cpp
)

add_executable(pscan_on_fli
    src/tools/pscan_on_fli.cpp
)
target_link_libraries(pscan_on_fli PRIVATE pscan_on_fli_core)
set_target_properties(pscan_on_fli PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(verify_adaptive_fli src/tools/verify_adaptive_fli.cpp)
target_link_libraries(verify_adaptive_fli PRIVATE pscan_on_fli_core)
set_target_properties(verify_adaptive_fli PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
target_link_libraries(fli_query_index PRIVATE fli_scan_core)
set_target_properties(fli_query_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(upi_build_index
    src/tools/upi_build_index.cpp
)
target_link_libraries(upi_build_index PRIVATE fli_index)
set_target_properties(upi_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(upi_query_index
    src/tools/upi_query_index.cpp
)
target_link_libraries(upi_query_index PRIVATE pscan_on_fli_core)
set_target_properties(upi_query_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(upi_promote_path
    src/tools/upi_promote_path.cpp
)
target_link_libraries(upi_promote_path PRIVATE pscan_on_fli_core)
set_target_properties(upi_promote_path PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(fli_equivalence_stats
    src/tools/fli_equivalence_stats.cpp
)

add_executable(eqi_build_index
    src/tools/eqi_build_index.cpp
)
target_link_libraries(eqi_build_index PRIVATE pscan_on_fli_core)
set_target_properties(eqi_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(pscan_on_eqi
    src/tools/pscan_on_eqi.cpp
)

add_executable(eqi_verify_vertex
    src/tools/eqi_verify_vertex.cpp
)

add_executable(sci_build_index
    src/tools/sci_build_index.cpp
)
target_link_libraries(sci_build_index PRIVATE pscan_on_fli_core)
set_target_properties(sci_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(pscan_on_sci
    src/tools/pscan_on_sci.cpp
)
target_link_libraries(pscan_on_sci PRIVATE pscan_on_fli_core)
set_target_properties(pscan_on_sci PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(sci_cost_probe
    src/tools/sci_cost_probe.cpp
)

add_executable(seci_build_index
    src/tools/seci_build_index.cpp
)
target_link_libraries(seci_build_index PRIVATE pscan_on_fli_core)
set_target_properties(seci_build_index PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

add_executable(pscan_on_seci
    src/tools/pscan_on_seci.cpp
)
target_link_libraries(pscan_on_seci PRIVATE pscan_on_fli_core)
set_target_properties(pscan_on_seci PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
set_target_properties(sci_cost_probe PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
target_link_libraries(eqi_verify_vertex PRIVATE pscan_on_fli_core)
set_target_properties(eqi_verify_vertex PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
target_link_libraries(pscan_on_eqi PRIVATE pscan_on_fli_core)
set_target_properties(pscan_on_eqi PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)
target_link_libraries(fli_equivalence_stats PRIVATE fli_index)
set_target_properties(fli_equivalence_stats PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
)

if(BUILD_PSCAN_BASELINE)
    add_executable(pscan_baseline
        third_party/pscan/main.cpp
        third_party/pscan/Graph.cpp
        third_party/pscan/Utility.cpp
    )

    target_include_directories(pscan_baseline PRIVATE third_party/pscan)

    if(MSVC)
        target_compile_options(pscan_baseline PRIVATE /O2 /W3)
    else()
        target_compile_options(pscan_baseline PRIVATE -O3 -Wall -Wextra)
    endif()

    set_target_properties(pscan_baseline PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
    )
endif()
