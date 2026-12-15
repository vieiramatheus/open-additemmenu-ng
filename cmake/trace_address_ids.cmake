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

	# The hook: kind ('I' ID, 'R' RelocationID, 'V' VariantID, 'O' VariantOffset), the three
	# runtimes' values (IDs, or the VR offset for 'V', or offsets for 'O'), and the offset this
	# game resolved. Declared in both headers, which don't include each other.
	#
	# A pointer the DLL fills in, rather than a function of ours the library calls: AIMProbe is
	# built from the same headers without the recorder, so for it the pointer stays empty. Each
	# FROM text below is copied from the library's headers at AIM_COMMONLIB_TAG.
	set(_hook [=[namespace REL
{
#ifndef AIM_TRACE_HOOK_DECLARED
#	define AIM_TRACE_HOOK_DECLARED
	// Added by open-additemmenu-ng's AIM_TRACE_ADDRESS_IDS build.
	inline void (*aim_trace_id)(char, std::uint64_t, std::uint64_t, std::uint64_t, std::size_t) noexcept = nullptr;
#endif
]=])
	set(_namespace "namespace REL\n{\n")

	# ID and RelocationID: address() goes through offset(), so the call there covers both.
	_aim_patch(include/REL/ID.h "${_namespace}" "${_hook}")
	_aim_patch(include/REL/ID.h
		"[[nodiscard]] std::size_t offset() const { return IDDB::get().id2offset(_id); }"
		"[[nodiscard]] std::size_t offset() const\n\t\t{\n\t\t\tconst auto o = IDDB::get().id2offset(_id);\n\t\t\tif (aim_trace_id) aim_trace_id('I', _id, _id, _id, o);\n\t\t\treturn o;\n\t\t}")
	_aim_patch(include/REL/ID.h
		"auto thisID = id();\n\t\t\treturn thisID ? IDDB::get().id2offset(thisID) : 0;"
		"auto thisID = id();\n\t\t\tconst std::size_t o = thisID ? IDDB::get().id2offset(thisID) : 0;\n\t\t\tif (aim_trace_id) aim_trace_id('R', _seID, _aeID, _vrID, o);\n\t\t\treturn o;")
	# VariantID's offset() returns from inside a switch, once per runtime. Renamed untraced_offset()
	# and wrapped, it needs one patch instead of one per return.
	_aim_patch(include/REL/ID.h
		"[[nodiscard]] std::size_t offset() const\n\t\t{\n\t\t\tswitch (Module::GetRuntime()) {"
		"[[nodiscard]] std::size_t offset() const\n\t\t{\n\t\t\tconst auto o = untraced_offset();\n\t\t\tif (aim_trace_id) aim_trace_id('V', _seID, _aeID, _vrOffset, o);\n\t\t\treturn o;\n\t\t}\n\n\t\t[[nodiscard]] std::size_t untraced_offset() const\n\t\t{\n\t\t\tswitch (Module::GetRuntime()) {")

	# VariantOffset: a fixed offset per runtime, no ID. Its offset() is SKYRIM_REL, which is
	# constexpr when the library targets a single runtime (REL/Common.h), so the call goes in
	# address(). A caller that reads offset() directly isn't recorded.
	_aim_patch(include/REL/Offset.h "${_namespace}" "${_hook}")
	_aim_patch(include/REL/Offset.h
		"auto thisOffset = offset();\n\t\t\treturn thisOffset ? base() + thisOffset : 0;\n\t\t}\n\n\t\t[[nodiscard]] SKYRIM_REL std::size_t offset() const noexcept"
		"auto thisOffset = offset();\n\t\t\tif (aim_trace_id) aim_trace_id('O', _seOffset, _aeOffset, _vrOffset, thisOffset);\n\t\t\treturn thisOffset ? base() + thisOffset : 0;\n\t\t}\n\n\t\t[[nodiscard]] SKYRIM_REL std::size_t offset() const noexcept")

	file(WRITE "${_traced_stamp}" "")
endif()

set(_commonlib_dir "${_traced_dir}")
