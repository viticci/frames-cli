import Darwin
import Foundation

/// The wire format: a 4-byte big-endian length, then that many bytes of
/// UTF-8 JSON. One request and one response per connection.
public enum HostFrame {
    public static let maxRequestBytes = 1 << 20

    public enum Failure: Error, Equatable {
        /// The peer closed or the read failed before a whole frame arrived.
        case truncated
        case empty
        case tooLarge
        case notAnObject
    }

    public static func encode(_ object: [String: Any]) throws -> Data {
        let body = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        var length = UInt32(body.count).bigEndian
        var frame = Data(bytes: &length, count: 4)
        frame.append(body)
        return frame
    }

    /// The body length a header announces. Rejects empty and oversized
    /// bodies before any of the body is read.
    public static func bodyLength(header: Data, limit: Int = maxRequestBytes) throws -> Int {
        guard header.count == 4 else { throw Failure.truncated }
        let length = header.reduce(0) { ($0 << 8) | Int($1) }
        guard length > 0 else { throw Failure.empty }
        guard length <= limit else { throw Failure.tooLarge }
        return length
    }

    public static func decodeBody(_ body: Data) throws -> [String: Any] {
        guard let object = try? JSONSerialization.jsonObject(with: body),
              let dictionary = object as? [String: Any] else {
            throw Failure.notAnObject
        }
        return dictionary
    }

    /// Reads one frame from `fd`. Blocking; bound it with socket timeouts.
    public static func read(_ fd: Int32, limit: Int = maxRequestBytes) throws -> [String: Any] {
        let length = try bodyLength(header: readExact(fd, 4), limit: limit)
        return try decodeBody(readExact(fd, length))
    }

    public static func write(_ fd: Int32, _ object: [String: Any]) throws {
        try writeAll(fd, encode(object))
    }

    public static func readExact(_ fd: Int32, _ count: Int) throws -> Data {
        var data = Data(count: count)
        var got = 0
        while got < count {
            let n = data.withUnsafeMutableBytes { raw in
                Darwin.read(fd, raw.baseAddress!.advanced(by: got), count - got)
            }
            if n < 0, errno == EINTR { continue }
            guard n > 0 else { throw Failure.truncated }
            got += n
        }
        return data
    }

    public static func writeAll(_ fd: Int32, _ data: Data) throws {
        try data.withUnsafeBytes { raw in
            var sent = 0
            while sent < raw.count {
                let n = Darwin.write(fd, raw.baseAddress!.advanced(by: sent), raw.count - sent)
                if n < 0, errno == EINTR { continue }
                guard n > 0 else { throw Failure.truncated }
                sent += n
            }
        }
    }
}
