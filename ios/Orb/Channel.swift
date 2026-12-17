import Foundation
import Network

/// One TCP server socket on the iPhone's loopback address. The PC reaches it over USB through
/// Apple's usbmuxd, so nothing is exposed on Wi-Fi. Only the newest connection is kept.
final class Channel {
    private let port: NWEndpoint.Port
    private let q: DispatchQueue
    private var listener: NWListener?
    private var conn: NWConnection?
    private let lock = NSLock()
    private var inflight = 0
    private var buf = Data()

    var onOpen: (() -> Void)?
    var onClose: (() -> Void)?
    var onLine: ((String) -> Void)?

    init(port: UInt16, name: String) {
        self.port = NWEndpoint.Port(rawValue: port)!
        q = DispatchQueue(label: "orb.net.\(name)")
    }

    func start() {
        q.async { self.listen() }
    }

    private func listen() {
        guard listener == nil else { return }
        let p = NWParameters.tcp
        if let tcp = p.defaultProtocolStack.transportProtocol as? NWProtocolTCP.Options {
            tcp.noDelay = true
        }
        p.requiredLocalEndpoint = NWEndpoint.hostPort(host: .ipv4(.loopback), port: port)
        p.allowLocalEndpointReuse = true
        let l: NWListener
        do {
            l = try NWListener(using: p)
        } catch {
            retry()
            return
        }
        l.newConnectionHandler = { [weak self] c in self?.accept(c) }
        l.stateUpdateHandler = { [weak self, weak l] st in
            guard let self else { return }
            switch st {
            case .failed, .cancelled:
                if self.listener === l {
                    self.listener = nil
                    l?.cancel()
                    self.retry()
                }
            default:
                break
            }
        }
        listener = l
        l.start(queue: q)
    }

    private func retry() {
        q.asyncAfter(deadline: .now() + 1) { self.listen() }
    }

    private func accept(_ c: NWConnection) {
        lock.lock()
        let old = conn
        conn = c
        inflight = 0
        lock.unlock()
        old?.cancel()
        buf.removeAll()
        c.stateUpdateHandler = { [weak self] st in
            guard let self else { return }
            switch st {
            case .ready:
                self.onOpen?()
            case .failed, .cancelled:
                self.closed(c)
            default:
                break
            }
        }
        c.start(queue: q)
        receive(c)
    }

    private func isCurrent(_ c: NWConnection) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return conn === c
    }

    private func closed(_ c: NWConnection) {
        lock.lock()
        let was = conn === c
        if was { conn = nil; inflight = 0 }
        lock.unlock()
        if was { onClose?() }
    }

    private func receive(_ c: NWConnection) {
        c.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, done, err in
            guard let self else { return }
            if let data, !data.isEmpty, self.isCurrent(c) {
                self.consume(data)
            }
            if done || err != nil {
                c.cancel()
                return
            }
            self.receive(c)
        }
    }

    private func consume(_ data: Data) {
        buf.append(data)
        while let nl = buf.firstIndex(of: 0x0A) {
            let lineData = buf[buf.startIndex..<nl]
            buf.removeSubrange(buf.startIndex...nl)
            if let line = String(data: lineData, encoding: .utf8) {
                let t = line.trimmingCharacters(in: .whitespacesAndNewlines)
                if !t.isEmpty { onLine?(t) }
            }
        }
        if buf.count > 1 << 20 { buf.removeAll() }   // no line is that long
    }

    /// Queues the bytes as one unit; packets from different threads never interleave.
    @discardableResult
    func send(_ d: Data) -> Bool {
        lock.lock()
        guard let c = conn else {
            lock.unlock()
            return false
        }
        inflight += d.count
        lock.unlock()
        let n = d.count
        c.send(content: d, completion: .contentProcessed { [weak self] err in
            guard let self else { return }
            self.lock.lock()
            if self.conn === c { self.inflight -= n }
            self.lock.unlock()
            if err != nil { c.cancel() }
        })
        return true
    }

    /// Bytes handed to the socket that the PC has not taken yet.
    var pending: Int {
        lock.lock()
        defer { lock.unlock() }
        return inflight
    }

    var isOpen: Bool {
        lock.lock()
        defer { lock.unlock() }
        return conn != nil
    }
}
