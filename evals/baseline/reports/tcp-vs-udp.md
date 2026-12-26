## Executive Summary  
TCP and UDP are the two most widely used transport protocols, each designed for different application needs. TCP offers reliable, ordered, connection‑oriented communication with flow and congestion control, making it ideal for data‑intensive services like HTTP and FTP. UDP provides a lightweight, connectionless datagram service with minimal overhead, suited for real‑time, latency‑sensitive applications such as VoIP and online gaming.  

## Key Findings  
- **Connection model**: TCP is connection‑oriented (three‑way handshake); UDP is connectionless.  
- **Reliability**: TCP guarantees delivery, ordering, and retransmission; UDP offers no such guarantees.  
- **Header size**: TCP headers range from 20–60 bytes; UDP headers are fixed at 8 bytes.  
- **Control mechanisms**: TCP implements flow and congestion control; UDP does not.  
- **Data handling**: TCP treats data as a continuous byte stream; UDP treats each datagram as an independent message.  
- **Broadcast/multicast**: TCP does not support broadcasting or multicasting; UDP does.  
- **Typical use cases**: TCP for HTTP/HTTPS, FTP, SMTP; UDP for DNS, DHCP, VoIP, video streaming, gaming.  
- **Performance**: TCP incurs higher overhead and lower speed; UDP has minimal overhead and higher speed.  
- **Error checking**: TCP performs extensive error checking and recovery; UDP performs only minimal error checking.  
- **Modern trends**: HTTP/3 uses UDP via QUIC, adding reliability on top of UDP.  

## Analysis  
TCP’s design prioritizes reliability and data integrity, which is essential for applications where missing or out‑of‑order data would be catastrophic. The three‑way handshake, sequence numbers, acknowledgments, and retransmission mechanisms ensure that every byte arrives correctly and in order. However, these features introduce additional latency and processing overhead, making TCP less suitable for time‑critical traffic.  

UDP, by contrast, eliminates the connection setup and teardown phases, and it does not maintain state about the data stream. This lightweight approach reduces protocol overhead and latency, enabling faster transmission of small, discrete messages. The lack of ordering and reliability guarantees means that applications must handle packet loss or reordering themselves if required, which is acceptable for many real‑time services where occasional loss is preferable to buffering delays.  

The choice between TCP and UDP ultimately depends on the application’s tolerance for latency versus the need for reliability. Modern protocols like QUIC illustrate that it is possible to combine UDP’s speed with custom reliability mechanisms, offering a middle ground that can adapt to varying network conditions.  

## References  
- GeeksforGeeks. “Differences Between TCP and UDP.” https://www.geeksforgeeks.org/computer-networks/differences-between-tcp-and-udp  
- PubNub. “TCP vs UDP.” https://www.pubnub.com/guides/tcp-vs-udp  
- Medium. “Exploring the Differences Between TCP and UDP – A Deep Dive Comparison.” https://medium.com/@nay1228/exploring-the-differences-between-tcp-and-udp-a-deep-dive-comparison-d6c42b2b1688  
- DesignGurus. “UDP vs TCP.” https://www.designgurus.io/blog/udp-vs-tcp  
- AlgoInsight. “TCP vs UDP.” https://algoinsight.io/articles/tcp-vs-udp  
- Enveu. “TCP vs UDP.” https://www.enveu.com/blog/tcp-vs-udp
