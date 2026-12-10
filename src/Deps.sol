// SPDX-License-Identifier: MIT
pragma solidity ^0.8.25;
// Pulls the ZKNOX ETHFALCON verifier into this build so the bench deploys the
// exact bytecode pinned in lib/ETHFALCON.
import {ZKNOX_ethfalcon} from "ETHFALCON/ZKNOX_ethfalcon.sol";
