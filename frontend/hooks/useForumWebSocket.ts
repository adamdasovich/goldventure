import { useEffect, useRef, useState, useCallback } from "react";

export interface ForumUser {
  id: number;
  username: string;
  full_name: string;
  user_type: string;
}

export interface ForumMessage {
  id: number;
  discussion: number;
  user: ForumUser;
  content: string;
  reply_to: number | null;
  is_edited: boolean;
  is_deleted: boolean;
  created_at: string;
  updated_at: string;
}

export interface TypingUser {
  user: ForumUser;
  is_typing: boolean;
}

interface WebSocketMessage {
  type: string;
  message?: ForumMessage;
  message_id?: number;
  error?: string;
  messages?: ForumMessage[];
  online_users?: ForumUser[];
  user?: ForumUser;
  user_id?: number;
  is_typing?: boolean;
  data?: {
    messages: ForumMessage[];
    online_users: ForumUser[];
  };
}

/** Reconnect backoff, capped (same as useEditorChat): a tab left open
 *  overnight must not hammer the server every 3 s while it is down. */
const RECONNECT_DELAYS = [2000, 4000, 8000, 15000, 30000];

interface UseForumWebSocketOptions {
  discussionId: number;
  token: string;
  onError?: (error: string) => void;
  /** Gate the connection: without it, callers that don't yet know the
   *  discussion id opened a socket to /ws/forum/0/, which the server
   *  rejected and the hook retried on a 3s loop until the real id loaded. */
  enabled?: boolean;
}

export function useForumWebSocket({
  discussionId,
  token,
  onError,
  enabled = true,
}: UseForumWebSocketOptions) {
  const [isConnected, setIsConnected] = useState(false);
  const [messages, setMessages] = useState<ForumMessage[]>([]);
  const [onlineUsers, setOnlineUsers] = useState<ForumUser[]>([]);
  const [typingUsers, setTypingUsers] = useState<Map<number, ForumUser>>(
    new Map(),
  );

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimeoutRef = useRef<NodeJS.Timeout | undefined>(undefined);
  const heartbeatIntervalRef = useRef<NodeJS.Timeout | undefined>(undefined);
  const attemptRef = useRef(0);
  // Set by disconnect(). A socket closed while still CONNECTING reports
  // code 1006, not the 1000 we asked for, so the close code alone cannot
  // tell an unmount from a dropped connection.
  const closingRef = useRef(false);

  // The reconnect timer fires long after the render that armed it, so it
  // goes through a ref to the current connect() rather than closing over the
  // one being defined.
  const connectRef = useRef<() => void>(() => {});

  const connect = useCallback(() => {
    if (!enabled || !discussionId) return;
    if (
      wsRef.current?.readyState === WebSocket.OPEN ||
      wsRef.current?.readyState === WebSocket.CONNECTING
    ) {
      return;
    }

    closingRef.current = false;
    const wsUrl = `${process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000"}/ws/forum/${discussionId}/`;
    // Token in the Sec-WebSocket-Protocol header ("jwt" + token), never the
    // URL; the server accepts the "jwt" subprotocol and echoes it.
    const ws = token
      ? new WebSocket(wsUrl, ["jwt", token])
      : new WebSocket(wsUrl);

    ws.onopen = () => {
      console.log("WebSocket connected");
      setIsConnected(true);
      attemptRef.current = 0;

      // Start heartbeat to maintain presence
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
          case "initial.state":
            if (data.data) {
              setMessages(data.data.messages);
              setOnlineUsers(data.data.online_users);
            }
            break;

          case "message.new":
            if (data.message) {
              setMessages((prev) => [...prev, data.message!]);
            }
            break;

          case "message.edited":
            if (data.message) {
              setMessages((prev) =>
                prev.map((msg) =>
                  msg.id === data.message!.id ? data.message! : msg,
                ),
              );
            }
            break;

          case "message.deleted":
            // Remove the message from the UI (backend sends message_id, not message object)
            setMessages((prev) =>
              prev.filter((msg) => msg.id !== data.message_id),
            );
            break;

          case "user.joined":
            if (data.user) {
              setOnlineUsers((prev) => {
                // Prevent duplicates
                if (prev.some((u) => u.id === data.user!.id)) {
                  return prev;
                }
                return [...prev, data.user!];
              });
            }
            break;

          case "user.left":
            if (data.user_id) {
              setOnlineUsers((prev) =>
                prev.filter((user) => user.id !== data.user_id),
              );
              setTypingUsers((prev) => {
                const updated = new Map(prev);
                updated.delete(data.user_id!);
                return updated;
              });
            }
            break;

          case "typing.indicator":
            if (data.user) {
              setTypingUsers((prev) => {
                const updated = new Map(prev);
                if (data.is_typing) {
                  updated.set(data.user!.id, data.user!);
                } else {
                  updated.delete(data.user!.id);
                }
                return updated;
              });
            }
            break;

          case "error":
            console.error("WebSocket error:", data);
            onError?.(data.error || "An error occurred");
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
      console.log("WebSocket closed:", event.code, event.reason);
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
        console.log("Attempting to reconnect...");
        connectRef.current();
      }, delay);
    };

    wsRef.current = ws;
  }, [discussionId, token, onError, enabled]);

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
  }, []);

  const sendMessage = useCallback(
    (content: string, replyTo?: number) => {
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
        onError?.("Not connected to server");
        return;
      }

      wsRef.current.send(
        JSON.stringify({
          type: "message.send",
          content,
          reply_to: replyTo,
        }),
      );
    },
    [onError],
  );

  const editMessage = useCallback(
    (messageId: number, content: string) => {
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
        onError?.("Not connected to server");
        return;
      }

      wsRef.current.send(
        JSON.stringify({
          type: "message.edit",
          message_id: messageId,
          content,
        }),
      );
    },
    [onError],
  );

  const deleteMessage = useCallback(
    (messageId: number) => {
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
        onError?.("Not connected to server");
        return;
      }

      wsRef.current.send(
        JSON.stringify({
          type: "message.delete",
          message_id: messageId,
        }),
      );
    },
    [onError],
  );

  const startTyping = useCallback(() => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

    wsRef.current.send(
      JSON.stringify({
        type: "typing.start",
      }),
    );
  }, []);

  const stopTyping = useCallback(() => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

    wsRef.current.send(
      JSON.stringify({
        type: "typing.stop",
      }),
    );
  }, []);

  useEffect(() => {
    // Disconnect and reconnect when token changes
    if (wsRef.current) {
      disconnect();
    }
    if (token && enabled && discussionId) {
      connect();
    }
    return () => {
      disconnect();
    };
  }, [token, enabled, discussionId, connect, disconnect]);

  return {
    isConnected,
    messages,
    onlineUsers,
    typingUsers: Array.from(typingUsers.values()),
    sendMessage,
    editMessage,
    deleteMessage,
    startTyping,
    stopTyping,
  };
}
