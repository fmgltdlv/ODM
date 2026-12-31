set(_SB_BINARY_DIR "${SB_BINARY_DIR}/pypopsift")

# Pypopsift
if(SB_ENABLE_CUDA)
    ExternalProject_Add(pypopsift
        DEPENDS           opensfm
        PREFIX            ${_SB_BINARY_DIR}
        TMP_DIR           ${_SB_BINARY_DIR}/tmp
        STAMP_DIR         ${_SB_BINARY_DIR}/stamp
        #--Download step--------------
        DOWNLOAD_DIR      ${SB_DOWNLOAD_DIR}
        GIT_REPOSITORY    https://github.com/OpenDroneMap/pypopsift
        GIT_TAG           fe2d1ccc63877ba315e65f34d2adeadd838b3ac3
        #--Update/Patch step----------
        UPDATE_COMMAND    ""
        #--Configure step-------------
        SOURCE_DIR        ${SB_SOURCE_DIR}/pypopsift
        CMAKE_ARGS
            -DCMAKE_BUILD_TYPE=${CMAKE_BUILD_TYPE}
            -DOUTPUT_DIR=${SB_INSTALL_DIR}/bin/opensfm/opensfm
            -DCMAKE_INSTALL_PREFIX=${SB_INSTALL_DIR}
            ${CONDA_CMAKE_ARGS}
            ${ARM64_CMAKE_ARGS}
        #--Build step-----------------
        BINARY_DIR        ${_SB_BINARY_DIR}
        #--Install step---------------
        INSTALL_DIR       ${SB_INSTALL_DIR}
        #--Output logging-------------
        LOG_DOWNLOAD      OFF
        LOG_CONFIGURE     OFF
        LOG_BUILD         OFF
        )
    if(WIN32)
        # The processes of OpenSfM only find the DLL next to the module
        if(CMAKE_BUILD_TYPE STREQUAL "Debug")
            set(_popsift_dll popsiftd.dll)
        else()
            set(_popsift_dll popsift.dll)
        endif()
        ExternalProject_Add_Step(pypopsift copy_dll
            COMMAND ${CMAKE_COMMAND} -E copy ${SB_INSTALL_DIR}/bin/${_popsift_dll} ${SB_INSTALL_DIR}/bin/opensfm/opensfm
            DEPENDEES install)
    endif()
else()
    message(STATUS "Skipping pypopsift: ODM_ENABLE_CUDA not set (use the pixi gpu env, or set ODM_ENABLE_CUDA=ON)")
endif()
