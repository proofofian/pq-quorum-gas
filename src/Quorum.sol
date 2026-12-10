// SPDX-License-Identifier: MIT
pragma solidity ^0.8.25;

/// @notice k-of-n signature checks, written the way a multisig, bridge committee
/// or oracle council checks a quorum: the signer set is stored on chain, each
/// signature names its signer by index, indices must strictly increase (no
/// signer counts twice), and a successful check consumes a nonce. Only the
/// signature scheme differs between the two contracts, so the gas difference
/// between them is the cost of the scheme.
///
/// Benchmark contracts only. Not audited. Do not hold value with them.

interface ISigVerifier {
    /// ERC-7913: returns ISigVerifier.verify.selector for a valid signature.
    function verify(bytes calldata pubkey, bytes32 digest, bytes calldata sig) external view returns (bytes4);
}

contract EcdsaQuorum {
    address[] public signers;
    uint256 public nonce;

    constructor(address[] memory s) {
        signers = s;
    }

    /// @param sigs 65-byte r || s || v signatures over digest
    function execute(bytes32 digest, uint256 threshold, uint256[] calldata who, bytes[] calldata sigs) external {
        require(who.length == sigs.length && who.length >= threshold, "quorum");
        uint256 last;
        for (uint256 i = 0; i < who.length; i++) {
            require(i == 0 || who[i] > last, "order");
            last = who[i];
            bytes calldata sig = sigs[i];
            require(sig.length == 65, "len");
            bytes32 r = bytes32(sig[0:32]);
            bytes32 s = bytes32(sig[32:64]);
            uint8 v = uint8(sig[64]);
            require(ecrecover(digest, v, r, s) == signers[who[i]], "sig");
        }
        nonce++;
    }
}

contract Erc7913Quorum {
    ISigVerifier public immutable verifier;
    address[] public keys; // ERC-7913 key handles (for ZKNOX Falcon, SSTORE2 pointers)
    uint256 public nonce;

    constructor(ISigVerifier v, address[] memory k) {
        verifier = v;
        keys = k;
    }

    function execute(bytes32 digest, uint256 threshold, uint256[] calldata who, bytes[] calldata sigs) external {
        require(who.length == sigs.length && who.length >= threshold, "quorum");
        uint256 last;
        for (uint256 i = 0; i < who.length; i++) {
            require(i == 0 || who[i] > last, "order");
            last = who[i];
            bytes4 ok = verifier.verify(abi.encodePacked(keys[who[i]]), digest, sigs[i]);
            require(ok == ISigVerifier.verify.selector, "sig");
        }
        nonce++;
    }
}
