// Package ratelimit 提供按 key 隔离的令牌桶。
//
// 设计取舍：
//   - 单进程内存实现，不引入 Redis：单机 Compose 部署（ADR-0008）下够用；
//   - 懒补充（每次 Allow 按时间差补令牌），没有后台 goroutine；
//   - 零值不可用；rps<=0 时 New 返回 nil，nil 接收者的 Allow 永远放行。
package ratelimit

import (
	"math"
	"sync"
	"time"
)

// Limiter 是按 key 隔离的令牌桶集合。
type Limiter struct {
	mu      sync.Mutex
	rps     float64
	burst   float64
	now     func() time.Time
	buckets map[string]*bucket
	calls   int
}

type bucket struct {
	tokens float64
	last   time.Time
}

const (
	// 每处理这么多次请求做一次空闲清理，避免 key 无限增长。
	pruneEvery = 4096
	// 空闲超过这个时长的桶直接丢弃（重新开始时是满桶，不影响公平性）。
	idleTTL = 10 * time.Minute
)

// New 创建限流器；rps 或 burst 非正时返回 nil（表示关闭）。
func New(rps float64, burst int, now func() time.Time) *Limiter {
	if rps <= 0 || burst <= 0 {
		return nil
	}
	if now == nil {
		now = time.Now
	}
	return &Limiter{
		rps:     rps,
		burst:   float64(burst),
		now:     now,
		buckets: make(map[string]*bucket),
	}
}

// Allow 尝试为 key 取一个令牌；被拒时返回建议的重试等待时长。
func (l *Limiter) Allow(key string) (bool, time.Duration) {
	if l == nil {
		return true, 0
	}

	l.mu.Lock()
	defer l.mu.Unlock()

	now := l.now()
	l.calls++
	if l.calls%pruneEvery == 0 {
		l.pruneLocked(now)
	}

	item, ok := l.buckets[key]
	if !ok {
		item = &bucket{tokens: l.burst, last: now}
		l.buckets[key] = item
	}

	if elapsed := now.Sub(item.last).Seconds(); elapsed > 0 {
		item.tokens = math.Min(l.burst, item.tokens+elapsed*l.rps)
		item.last = now
	}

	if item.tokens >= 1 {
		item.tokens--
		return true, 0
	}

	retry := time.Duration((1 - item.tokens) / l.rps * float64(time.Second))
	if retry < time.Millisecond {
		retry = time.Millisecond
	}
	return false, retry
}

func (l *Limiter) pruneLocked(now time.Time) {
	for key, item := range l.buckets {
		// 只有已经补满的桶才能安全丢弃：补满后行为与新建一致。
		refilled := item.tokens+now.Sub(item.last).Seconds()*l.rps >= l.burst
		if refilled && now.Sub(item.last) > idleTTL {
			delete(l.buckets, key)
		}
	}
}

// Len 返回当前跟踪的 key 数量，仅用于测试与观测。
func (l *Limiter) Len() int {
	if l == nil {
		return 0
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	return len(l.buckets)
}
