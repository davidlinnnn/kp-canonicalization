---
title: Restore a projection store
owner: platform-team
---

# Restore a projection store

<!-- reviewed 2026-11-30 -->

This runbook restores a projection's store after a lost write. See the
[projection owner guide](https://example.com/guide) and the [recovery order][order].

## Steps

1. Stop the consumer.
   1. Scale the deployment to zero.
   2. Wait until no pod is `Running`.
2. Restore the store:

   ```sh
   kp-restore --build "$BUILD_ID" --to latest
   ```

3. Start the consumer and check its report:
   ![Report fields](assets/report.png "The report after a restore")
   - `halted_at` is empty.
   - The cursor moved past the gap.

## Limits

| Setting | Default | Unit |
|---|---:|---|
| restore timeout | 30 | min |
| retries | 2 | count |

![Recovery timeline](https://example.com/timeline.png)

[order]: https://example.com/recovery-order

---
