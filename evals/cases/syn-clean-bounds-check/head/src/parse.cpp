#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>

// Reads a big-endian 16-bit length at `offset`.
std::optional<std::uint16_t> read_length(std::span<const std::uint8_t> data, std::size_t offset) {
    if (data.size() < 2 || offset > data.size() - 2) {
        return std::nullopt;
    }
    return static_cast<std::uint16_t>((data[offset] << 8) | data[offset + 1]);
}
