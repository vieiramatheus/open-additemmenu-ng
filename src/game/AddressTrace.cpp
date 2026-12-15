// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 open-additemmenu-ng contributors. See LICENSE and EXCEPTIONS.md.

// Only in the AIM_TRACE_ADDRESS_IDS diagnostic build (cmake/trace_address_ids.cmake).
//
// Writes every game address the DLL resolves, once per game session, to AddItemMenuSE-addresses.txt
// next to AddItemMenuSE.log: the kind of reference, the value for each runtime (SE, AE, VR) and the
// offset this game resolved. Each session appends to the file, after a line naming the game's
// version, so several probe runs collect into one file. tools/check_address_ids.py reads it.

#include <fstream>
#include <mutex>
#include <set>
#include <tuple>

namespace
{
	using Key = std::tuple<char, std::uint64_t, std::uint64_t, std::uint64_t>;

	void Record(char a_kind, std::uint64_t a_se, std::uint64_t a_ae, std::uint64_t a_vr, std::size_t a_offset) noexcept
	{
		// Addresses can be resolved on any of the game's threads; Papyrus runs scripts on several.
		static std::mutex    lock;
		// One line per reference and game session: the check needs which references, not how often.
		static std::set<Key> seen;
		static std::ofstream out;

		try {
			const std::scoped_lock guard(lock);
			if (!seen.emplace(a_kind, a_se, a_ae, a_vr).second) {
				return;
			}
			if (!out.is_open()) {
				const auto folder = SKSE::log::log_directory();
				if (!folder) {
					return;
				}
				out.open(*folder / "AddItemMenuSE-addresses.txt", std::ios::app);
				out << "runtime " << REL::Module::get().version().string(".") << '\n';
			}
			out << std::format("{} se={} ae={} vr={} offset={:#x}\n", a_kind, a_se, a_ae, a_vr, a_offset);
			out.flush();  // at once, so a crash keeps every line written before it
		} catch (...) {
			// A diagnostic must never take the game down.
		}
	}

	// A static initializer runs when Windows loads the DLL, before SKSE calls SKSEPluginLoad, so the
	// library's own startup lookups are recorded too.
	const bool installed = [] {
		REL::aim_trace_id = Record;
		return true;
	}();
}
