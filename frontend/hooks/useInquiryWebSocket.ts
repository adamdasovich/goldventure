import { useEffect, useRef, useState, useCallback } from "react";

export interface InquiryMessage {
  id: number;
  inquiry_id: number;
  sender: number;
  sender_name: string;
  sender_email: string;
  message: string;
  is_read: boolean;
  is_from_prospector: boolean;
  created_at: string;
}

interface WebSocketMessage {
  type: string;
  message?: InquiryMessage;
  error?: string;
  inquiry_id?: number;
  user_id?: number;
  is_typing?: boolean;
  read_by?: number;
  message_ids?: number[];
}

/** Reconnect backoff, capped (same as useEditorChat). */
const RECONNECT_DELAYS = [2000, 4000, 8000, 15000, 30000];

interface UseInquiryWebSocketOptions {
  token: string;
  onNewMessage?: (message: InquiryMessage) => void;
  onMessageSent?: (message: InquiryMessage) => void;
  onMessagesRead?: (inquiryId: number, messageIds: number[]) => void;
  onTypingIndicator?: (
    inquiryId: number,
    userId: number,
    isTyping: boolean,
  ) => void;
  onError?: (error: string) => void;
}

export function useInquiryWebSocket({
  token,
  onNewMessage,
  onMessageSent,
  onMessagesRead,
  onTypingIndicator,
  onError,
}: UseInquiryWebSocketOptions) {
  const [isConnected, setIsConnected] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimeoutRef = useRef<NodeJS.Timeout | undefined>(undefined);
  const heartbeatIntervalRef = useRef<NodeJS.Timeout | undefined>(undefined);
  const attemptRef = useRef(0);
  // Set by disconnect(): a socket closed while CONNECTING reports 1006, so
  // the close code alone cannot tell an unmount from a dropped connection.
  const closingRef = useRef(false);

  // Store callbacks in refs to prevent reconnection on callback changes
  const onNewMessageRef = useRef(onNewMessage);
  const onMessageSentRef = useRef(onMessageSent);
  const onMessagesReadRef = useRef(onMessagesRead);
  const onTypingIndicatorRef = useRef(onTypingIndicator);
  const onErrorRef = useRef(onError);

  // Update refs when callbacks change
  useEffect(() => {
    onNewMessageRef.current = onNewMessage;
  }, [onNewMessage]);

  useEffect(() => {
    onMessageSentRef.current = onMessageSent;
  }, [onMessageSent]);

  useEffect(() => {
    onMessagesReadRef.current = onMessagesRead;
  }, [onMessagesRead]);

  useEffect(() => {
    onTypingIndicatorRef.current = onTypingIndicator;
  }, [onTypingIndicator]);

  useEffect(() => {
    onErrorRef.current = onError;
  }, [onError]);

  // The reconnect timer fires long after the render that armed it, so it
  // goes through a ref to the current connect() rather than closing over the
  // one being defined.
  const connectRef = useRef<() => void>(() => {});

  const connect = useCallback(() => {
    if (!token) return;

    // Don't reconnect if already connected or connecting
    if (
      wsRef.current?.readyState === WebSocket.OPEN ||
      wsRef.current?.readyState === WebSocket.CONNECTING
    ) {
      return;
    }

    closingRef.current = false;
    const wsUrl = `${process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000"}/ws/inbox/`;
    // Token in the Sec-WebSocket-Protocol header ("jwt" + token), never the
    // URL; the server accepts the "jwt" subprotocol and echoes it.
    const ws = new WebSocket(wsUrl, ["jwt", token]);

    ws.onopen = () => {
      console.log("Inbox WebSocket connected");
      setIsConnected(true);
      attemptRef.current = 0;

      // Start heartbeat to maintain connection
      if (heartbeatIntervalRef.current) {
        clearInterval(heartbeatIntervalRef.current);
      }
      heartbeatIntervalRef.current = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "presence.update" }));
        }
      }, 30000); // Every 30 seconds
    };

    ws.onmessage = (event) => {
      try {
        const data: WebSocketMessage = JSON.parse(event.data);

        switch (data.type) {
          case "connection.established":
            console.log("Inbox WebSocket connection established");
            break;

          case "message.new":
            if (data.message && onNewMessageRef.current) {
              onNewMessageRef.current(data.message);
            }
            break;

          case "message.sent":
            if (data.message && onMessageSentRef.current) {
              onMessageSentRef.current(data.message);
            }
            break;

          case "messages.read":
            if (
              data.inquiry_id &&
              data.message_ids &&
              onMessagesReadRef.current
            ) {
              onMessagesReadRef.current(data.inquiry_id, data.message_ids);
            }
            break;

          case "typing.indicator":
            if (
              data.inquiry_id !== undefined &&
              data.user_id !== undefined &&
              data.is_typing !== undefined &&
              onTypingIndicatorRef.current
            ) {
              onTypingIndicatorRef.current(
                data.inquiry_id,
                data.user_id,
                data.is_typing,
              );
            }
            break;

          case "error":
            console.error("Inbox WebSocket error:", data.error);
            onErrorRef.current?.(data.error || "An error occurred");
            break;

          default:
            console.log("Unknown message type:", data.type);
        }
      } catch (err) {
        console.error("Failed to parse WebSocket message:", err);
      }
    };

    ws.onerror = () => {
      // WebSocket error event doesn't provide useful error details
      // Errors will be handled in onclose event
    };

    ws.onclose = (event) => {
      console.log("Inbox WebSocket closed:", event.code, event.reason);
      setIsConnected(false);
      if (wsRef.current === ws) wsRef.current = null;

      // Clear heartbeat
      if (heartbeatIntervalRef.current) {
        clearInterval(heartbeatIntervalRef.current);
      }

      // Deliberate close (unmount, token change): no reconnect.
      if (closingRef.current || event.code === 1000) return;
      const delay =
        RECONNECT_DELAYS[
          Math.min(attemptRef.current, RECONNECT_DELAYS.length - 1)
        ];
      attemptRef.current += 1;
      reconnectTimeoutRef.current = setTimeout(() => {
        console.log("Attempting to reconnect inbox WebSocket...");
        connectRef.current();
      }, delay);
    };

    wsRef.current = ws;
  }, [token]); // Only depend on token, not callbacks

  useEffect(() => {
    connectRef.current = connect;
  }, [connect]);

  const disconnect = useCallback(() => {
    closingRef.current = true;
    if (heartbeatIntervalRef.current) {
      clearInterval(heartbeatIntervalRef.current);
    }
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current);
    }
    if (wsRef.current) {
      wsRef.current.close(1000, "User disconnected");
      wsRef.current = null;
    }
    setIsConnected(false);
  }, []);

  const sendMessage = useCallback((inquiryId: number, content: string) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
      onErrorRef.current?.("Not connected to server");
      return false;
    }

    wsRef.current.send(
      JSON.stringify({
        type: "message.send",
        inquiry_id: inquiryId,
        content,
      }),
    );
    return true;
  }, []);

  const markMessagesRead = useCallback(
    (inquiryId: number, messageIds?: number[]) => {
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
        return;
      }

      wsRef.current.send(
        JSON.stringify({
          type: "message.read",
          inquiry_id: inquiryId,
          message_ids: messageIds || [],
        }),
      );
    },
    [],
  );

  const startTyping = useCallback((inquiryId: number) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

    wsRef.current.send(
      JSON.stringify({
        type: "typing.start",
        inquiry_id: inquiryId,
      }),
    );
  }, []);

  const stopTyping = useCallback((inquiryId: number) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

    wsRef.current.send(
      JSON.stringify({
        type: "typing.stop",
        inquiry_id: inquiryId,
      }),
    );
  }, []);

  useEffect(() => {
    if (token) {
      connect();
    }
    return () => {
      disconnect();
    };
  }, [token, connect, disconnect]);

  return {
    isConnected,
    sendMessage,
    markMessagesRead,
    startTyping,
    stopTyping,
    reconnect: connect,
  };
}
