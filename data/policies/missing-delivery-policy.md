---
policy_id: missing-delivery-policy
policy_type: missing_delivery
version: v1
title: Missing or Lost Delivery Policy
effective: 2026-09-01
---

## 1. Scope
This policy applies when a parcel has not arrived, when tracking shows it as lost, or when tracking says delivered but the customer cannot find it.

## 2. Parcel still in transit
If tracking shows LABEL_CREATED, IN_TRANSIT or OUT_FOR_DELIVERY, the parcel is not considered missing yet. The customer should wait until 3 business days after the estimated delivery date before reporting it missing. If no estimated date is available, the customer should wait 10 business days from shipping.

## 3. Marked delivered but not received
If tracking shows DELIVERED but the customer has not received the parcel, the customer should first check with neighbours, building reception and safe places around the door. If it is still missing after 48 hours, a carrier investigation is opened by a human agent. Refunds are not issued automatically in this situation.

## 4. Lost by the carrier
If the carrier marks the parcel as LOST, the customer is eligible for a full refund of the order total or a free replacement, without needing to wait.

## 5. Delivery exception
If tracking shows EXCEPTION (for example address problems or damage in transit), the assistant should explain the status and open a support case so a human agent can contact the carrier.
