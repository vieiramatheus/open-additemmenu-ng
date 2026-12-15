# SPDX-License-Identifier: GPL-3.0-or-later
#
# AIM_TRACE_ADDRESS_IDS: a diagnostic build that records every game address the DLL resolves.
#
# The DLL never names a game address itself: CommonLibSSE-NG's functions do, through Address
# Library IDs (REL::ID, REL::RelocationID, REL::VariantID) or, rarely, fixed offsets per runtime
# (REL::VariantOffset). Each of those classes resolves its address in one small inline function.
# This file copies the library's sources into the build folder and adds one call to each of those
# functions, through a function pointer the DLL sets (src/game/AddressTrace.cpp). The shared
# sources in FETCHCONTENT_BASE_DIR stay untouched, so normal builds never see the change.
#
# A probe run with the traced DLL then lists, for every address it used, the ID for each runtime
# (SE, AE, VR), and tools/check_address_ids.py looks those IDs up in the Address Library files of
# versions nobody here can run, such as GOG 1.6.1179 and VR 1.4.15.
#
# Sets _commonlib_dir to the patched copy.

set(_traced_dir "${CMAKE_BINARY_DIR}/commonlibsse-traced")
# Named after the library's release, so moving to another release makes a fresh copy. Editing
# the patches below doesn't: delete commonlibsse-traced in the build folder after changing them.
set(_traced_stamp "${_traced_dir}/.aim-traced-${AIM_COMMONLIB_TAG}")

if(NOT EXISTS "${_traced_stamp}")
	file(REMOVE_RECURSE "${_traced_dir}")
	file(COPY "${commonlibsse_SOURCE_DIR}/" DESTINATION "${_traced_dir}")

	# Replaces one exact piece of a copied file, and stops if the library's code no longer
	# matches, so a library update can't silently produce an untraced build.
	function(_aim_patch FILE FROM TO)
		file(READ "${_traced_dir}/${FILE}" _text)
		string(FIND "${_text}" "${FROM}" _at)
		if(_at EQUAL -1)
			message(FATAL_ERROR "AIM_TRACE_ADDRESS_IDS: ${FILE} changed in CommonLibSSE-NG ${AIM_COMMONLIB_TAG}; update cmake/trace_address_ids.cmake")
		endif()
		string(REPLACE "${FROM}" "${TO}" _text "${_text}")
		file(WRITE "${_traced_dir}/${FILE}" "${_text}")
	endfunction()

	file(WRITE "${_traced_stamp}" "")
endif()

set(_commonlib_dir "${_traced_dir}")
