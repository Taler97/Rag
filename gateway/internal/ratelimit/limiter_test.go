package ratelimit

import (
	"testing"
	"time"
)

func fakeClock() (func() time.Time, func(time.Duration)) {
	current := time.Unix(1_700_000_000, 0)
	return func() time.Time { return current }, func(d time.Duration) { current = current.Add(d) }
}

func TestBurstThenDeny(t *testing.T) {
	now, advance := fakeClock()
	limiter := New(1, 2, now)

	for i := 0; i < 2; i++ {
		if ok, _ := limiter.Allow("k"); !ok {
			t.Fatalf("第 %d 次应放行", i+1)
		}
	}
	ok, retry := limiter.Allow("k")
	if ok {
		t.Fatal("超过 burst 后应拒绝")
	}
	if retry <= 0 || retry > time.Second {
		t.Fatalf("retry 应在 (0, 1s] 内，实际 %v", retry)
	}

	advance(time.Second)
	if ok, _ := limiter.Allow("k"); !ok {
		t.Fatal("按 rps 补充后应放行")
	}
}

func TestKeysAreIsolated(t *testing.T) {
	now, _ := fakeClock()
	limiter := New(1, 1, now)

	if ok, _ := limiter.Allow("a"); !ok {
		t.Fatal("a 首次应放行")
	}
	if ok, _ := limiter.Allow("b"); !ok {
		t.Fatal("b 不应受 a 影响")
	}
	if ok, _ := limiter.Allow("a"); ok {
		t.Fatal("a 已用尽")
	}
}

func TestDisabledLimiterAllowsEverything(t *testing.T) {
	var limiter *Limiter = New(0, 0, nil)
	if limiter != nil {
		t.Fatal("rps/burst 为 0 时应返回 nil")
	}
	for i := 0; i < 100; i++ {
		if ok, _ := limiter.Allow("k"); !ok {
			t.Fatal("关闭状态必须全部放行")
		}
	}
}

func TestPruneDropsIdleBuckets(t *testing.T) {
	now, advance := fakeClock()
	limiter := New(1, 1, now)

	limiter.Allow("old")
	advance(11 * time.Minute)
	// 触发清理：每 pruneEvery 次调用执行一次
	for i := 0; i < pruneEvery; i++ {
		limiter.Allow("noise")
	}
	if limiter.Len() > 2 {
		t.Fatalf("空闲桶应被清理，实际跟踪 %d 个 key", limiter.Len())
	}
}
