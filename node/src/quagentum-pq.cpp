// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// Post-quantum key and signature helper. Reads one request per line from stdin, so that
// seeds never appear in the process list:
//   key    ml|slh SEED            -> public key
//   sign   ml|slh SEED RND32 MSG  -> signature
//   verify ml|slh PUBKEY SIG MSG  -> 1 or 0
// All values are hex. A bad request gives "error" and a non-zero exit code.

#include <script/pqsig.h>
#include <support/allocators/secure.h>
#include <support/cleanse.h>
#include <util/strencodings.h>

#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cstddef>
#include <iostream>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

using Bytes = std::vector<unsigned char>;

/** Request arguments, which include secret seeds. Wiped when the request is done. */
struct Args : std::vector<Bytes> {
    ~Args() { for (Bytes& b : *this) memory_cleanse(b.data(), b.size()); }
};

static bool Handle(std::string_view line, std::string& out)
{
    std::vector<std::string_view> w; // views, so that there is no second copy to wipe
    for (std::string_view rest{line}; !rest.empty();) {
        const size_t end{std::min(rest.find(' '), rest.size())};
        if (end > 0) w.push_back(rest.substr(0, end));
        rest.remove_prefix(std::min(end + 1, rest.size()));
    }
    if (w.size() < 3 || (w[1] != "ml" && w[1] != "slh")) return false;
    const PQScheme scheme{w[1] == "ml" ? PQScheme::MLDSA44 : PQScheme::SLHDSA_SHA2_128S};
    Args a;
    for (size_t i = 2; i < w.size(); ++i) {
        auto v{TryParseHex<unsigned char>(w[i])};
        if (!v) return false;
        a.push_back(std::move(*v));
    }
    if (w[0] == "verify" && a.size() == 3) {
        out = PQVerify(scheme, a[2], a[1], a[0]) ? "1" : "0";
        return true;
    }
    if (!(w[0] == "key" && a.size() == 1) && !(w[0] == "sign" && a.size() == 3)) return false;
    Bytes pk, sig;
    std::vector<unsigned char, secure_allocator<unsigned char>> sk(GetPQSchemeInfo(scheme).seckey_size);
    if (!PQKeyFromSeed(scheme, a[0], pk, sk)) return false;
    if (w[0] == "key") {
        out = HexStr(pk);
        return true;
    }
    if (!PQSign(scheme, a[2], sk, pk, a[1], sig)) return false;
    out = HexStr(sig);
    return true;
}

/** Longest request. The largest one, an SLH-DSA verification, is about 16,000 characters. */
static constexpr size_t MAX_LINE{1 << 16};

using SecureBuffer = std::vector<char, secure_allocator<char>>;

/** Read one line into buf, without the newline, straight from the descriptor: the buffer inside std::cin
 *  would keep a copy of the seeds. Returns false at the end of the input, on an error, or if the line
 *  is too long; only the first of these leaves failed unset. */
static bool ReadLine(SecureBuffer& buf, size_t& len, bool& failed)
{
    len = 0;
    while (true) {
        char c;
        const ssize_t n{read(STDIN_FILENO, &c, 1)};
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
            failed = n < 0;
            return !failed && len > 0; // a last line may have no newline
        }
        if (c == '\n') return true;
        if (len == buf.size()) {
            failed = true;
            return false;
        }
        buf[len++] = c;
    }
}

int main()
{
    SecureBuffer line(MAX_LINE);
    std::string out;
    size_t len;
    bool failed{false};
    while (ReadLine(line, len, failed)) {
        const bool ok{Handle({line.data(), len}, out)}; // a NUL in the line is not hex: an error
        memory_cleanse(line.data(), len);
        if (!ok) {
            std::cout << "error" << std::endl;
            return 1;
        }
        std::cout << out << std::endl;
    }
    if (failed) {
        std::cout << "error" << std::endl;
        return 1;
    }
}
